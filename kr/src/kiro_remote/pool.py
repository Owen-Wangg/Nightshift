"""Warm session pool: `kr pool start N`, `kr pool status`, `kr pool stop`.

A pool session is a microVM that already booted and holds the exec workspace of this repository with its
kr/.venv synced. kr shard and every new work session (kr exec, run, merge) take an idle one before starting a cold one.

Pool membership lives in pool.json next to state.json (the ids only; ages and idle times come from the
session records in state.json). A session is busy while it runs a job kr started (a recorded job without an
exit code in S3). Idle pool sessions bill until the idle timeout or `kr pool stop`.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from .aws import parallel_map
from .config import KrError, State, atomic_write, config_dir, file_lock, pool_topup_enabled
from .gitlocal import _join
from .output import say
from .remote import new_session_id
from .sessions import _refuse_unreadable, duration, probably_alive, rejected_session_id

if TYPE_CHECKING:
    from .commands import Context

MAX_POOL = 16
CLAIM_SECONDS = 120  # a claimed session counts as taken until its job is recorded
WARM_COMMAND = ("if [ -f kr/pyproject.toml ]; then (cd kr && uv sync); else echo warm; fi")


def _path():
    return config_dir() / "pool.json"


def _read() -> tuple[dict[str, float], dict[str, str]]:
    """(session id -> time of the last claim (0 when free), session id -> slug of the warmed repository)."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8-sig"))
        sessions = {str(k): float(v) for k, v in data["sessions"].items()}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {}, {}
    repos = data.get("repos")
    repos = {str(k): str(v) for k, v in repos.items() if v} if isinstance(repos, dict) else {}
    return sessions, repos


def _size_path():
    return config_dir() / "pool-size.json"


def pool_size() -> int:
    """The size the pool is refilled to after a claim (set by `kr pool start`); 0 when unknown."""
    try:
        return max(int(json.loads(_size_path().read_text(encoding="utf-8-sig"))["size"]), 0)
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def _load() -> dict[str, float]:
    return _read()[0]


def _write(sessions: dict[str, float], repos: dict[str, str]) -> None:
    data = {"sessions": sessions, "repos": {k: v for k, v in repos.items() if k in sessions}}
    atomic_write(_path(), json.dumps(data, indent=2) + "\n")


def _update(change) -> dict[str, float]:
    """Run change(sessions, repos) under the pool lock and save when it changed anything."""
    with file_lock(_path().with_suffix(".lock")):
        sessions, repos = _read()
        before = (dict(sessions), dict(repos))
        change(sessions, repos)
        if (sessions, repos) != before:  # nothing to record: don't create pool.json
            _write(sessions, repos)
        return sessions


def pool_ids() -> set[str]:
    return set(_load())


def add(session_id: str, repo: str | None = None) -> None:
    """Put a warm session in the pool, free to claim. repo is the slug of the repository it was warmed for."""
    def put(sessions, repos):
        sessions[session_id] = 0.0
        if repo:
            repos[session_id] = repo
    _update(put)


def release(session_id: str) -> None:
    """Make a claimed pool session claimable again (a healthy session a run is done with)."""
    def free(sessions, _repos):
        if session_id in sessions:
            sessions[session_id] = 0.0
    if _path().exists():
        _update(free)


def refresh(session_id: str) -> None:
    """Restart the claim window of a pool session (its job was just recorded, so it counts as taken)."""
    def stamp(sessions, _repos):
        if session_id in sessions:
            sessions[session_id] = time.time()
    if _path().exists():
        _update(stamp)


def forget(session_ids) -> None:
    session_ids = list(session_ids)
    if not session_ids or not _path().exists():
        return

    def drop(sessions, repos):
        for session_id in session_ids:
            sessions.pop(session_id, None)
            repos.pop(session_id, None)
    _update(drop)


def is_busy(ctx: Context, session_id: str, jobs=None) -> bool:
    """True while a job kr recorded on this session has no exit code (and a heartbeat is not stale).
    jobs is the job list to look at; the default is the one saved on disk right now, not the list this
    process loaded at start (another kr process may have recorded a job since).
    The jobs are checked in parallel; one already seen finished is skipped.
    Errors reading S3 count as busy: taking a busy session would slow two jobs down."""
    from . import commands as c

    if jobs is None:
        jobs = State.load().jobs
    finished = ctx.__dict__.setdefault("_finished_jobs", set())  # seen with an exit code: no second S3 read
    mine = [job for job in jobs if job.session == session_id and job.id not in finished]
    if not mine:
        return False
    lock = threading.Lock()
    box: list = []

    def states():  # ask the live session at most once, and only when S3 is silent
        with lock:
            if not box:
                box.append(c.SessionStates(ctx.remote(session_id)))
            return box[0]

    def running(job) -> bool:
        if c._exit_code(ctx, job.id) is not None:
            finished.add(job.id)
            return False
        return not c.looks_dead(ctx, states(), job.id, job.started)

    # parallel_map returns an exception in the job's slot: an error counts as busy
    return any(result is not False for result in parallel_map(running, mine))


def busy_sessions(ctx: Context, state: State, idle_timeout: int, now: float) -> frozenset[str]:
    """Ids of recorded sessions that look idle by kr's own clock but run a job without an exit code.
    Only those are looked up (one S3 read per job), so a listing of fresh sessions costs nothing."""
    ids = [r.id for r in state.sessions
           if r.id not in state.stopped and not probably_alive(r, idle_timeout, now)
           and any(job.session == r.id for job in state.jobs)]
    # one round of S3 reads for all sessions together; an error counts as busy, like in is_busy
    return frozenset(i for i, busy in zip(ids, parallel_map(lambda i: is_busy(ctx, i, state.jobs), ids))
                     if busy is not False)


@contextlib.contextmanager
def keep_claimed(session_id: str, every: float = CLAIM_SECONDS / 3):
    """Hold a claim while a long start step (snapshot, upload, import) runs: the claim window restarts every
    `every` seconds, so a parallel claim cannot take the session before its job is recorded."""
    done = threading.Event()

    def beat():
        while not done.wait(every):
            with contextlib.suppress(Exception):  # only a shorter claim window is lost
                refresh(session_id)

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        _join(thread)


_HELD: dict[str, contextlib.ExitStack] = {}
_HELD_LOCK = threading.Lock()


def hold(session_id: str) -> None:
    """Keep a claimed session claimed (its lease is renewed) until release_hold: from the claim until the job is recorded."""
    with _HELD_LOCK:
        if session_id not in _HELD:
            stack = contextlib.ExitStack()
            stack.enter_context(keep_claimed(session_id))
            _HELD[session_id] = stack


def release_hold(session_id: str | None = None) -> None:
    """End the hold of one session (or of all when none is named). Never raises."""
    with _HELD_LOCK:
        ids = list(_HELD) if session_id is None else [session_id]
        stacks = [_HELD.pop(i) for i in ids if i in _HELD]
    for stack in stacks:
        with contextlib.suppress(Exception):
            stack.close()


def claim_many(ctx: Context, count: int, mode: str = "exec", repo: str | None = None, keep: bool = False) -> list[str]:
    """Claim up to count idle pool sessions (fewer when fewer are idle). Never raises."""
    sessions: list[str] = []
    while len(sessions) < count:
        session = claim(ctx, mode, repo, keep)
        if session is None or session in sessions:
            break
        sessions.append(session)
    return sessions


FAN_JOBS_PER_VM = 3  # kr fan --new-session puts at most this many jobs on one pool session


def fan_groups(ctx: Context, count: int, repo: str | None = None) -> list[tuple[str, list[int]]]:
    """Spread count fan jobs over idle pool sessions: [(session id, job indexes)], round robin, at most
    FAN_JOBS_PER_VM jobs per session when enough sessions are idle (with fewer, each takes more). The
    sessions are claimed. [] when there is no pool or no idle member: the caller starts a session as before."""
    try:
        if not _load():
            return []
    except Exception:  # noqa: BLE001
        return []
    sessions = claim_many(ctx, min(count, -(-count // FAN_JOBS_PER_VM)), "fan", repo, keep=True)
    groups = [(session, []) for session in sessions]
    for index in range(count if sessions else 0):
        groups[index % len(groups)][1].append(index)
    return groups


def claim(ctx: Context, mode: str = "exec", repo: str | None = None, keep: bool = False) -> str | None:
    """Take an idle, probably alive pool session, or None. Never raises: a pool problem means a cold start.
    With repo (a slug), sessions warmed for that repository come first, then ones with no recorded
    repository, then ones warmed for another repository. With keep, the claim stays held (renewed) until
    release_hold(session) or until a job is recorded on the session: call it once the start is over."""
    try:
        members, repos = _read()
        if not members:
            return None
        now = time.time()
        state = State.load()
        records = {r.id: r for r in state.sessions if r.id not in state.stopped}
        def rank(item):
            warmed = repos.get(item[0])
            return (0 if not repo or warmed == repo else 1 if warmed is None else 2, item[1])

        candidates = []
        for session_id, claimed in sorted(members.items(), key=rank):
            record = records.get(session_id)
            if record is None or now - claimed < CLAIM_SECONDS or not probably_alive(record, ctx.cfg.idle_timeout, now):
                continue
            candidates.append(session_id)
        # One round of S3 reads for all candidates together instead of one after the other.
        busy = parallel_map(lambda sid: is_busy(ctx, sid, state.jobs), candidates)
        for session_id, is_b in zip(candidates, busy):
            if is_b is not False:  # True, or an error while reading: busy
                continue
            taken: list[bool] = []

            def take(sessions, _repos, session_id=session_id, taken=taken):
                if time.time() - sessions.get(session_id, 0.0) >= CLAIM_SECONDS:
                    sessions[session_id] = time.time()
                    taken.append(True)
            _update(take)
            if taken:
                ctx.state.track_session(session_id, mode)
                if keep:
                    hold(session_id)
                topup(ctx)
                return session_id
    except Exception as error:  # noqa: BLE001
        say(f"Couldn't use the warm pool ({error}); starting a cold session.")
    return None


TOPUP_WINDOW = 300  # seconds a requested top-up counts as still warming
TOPUP_LOG_MAX = 1_000_000  # bytes; pool-topup.log is emptied before an append past this size
TOPUP_ENV = "KR_POOL_TOPUP_CHILD"  # set on the detached `kr pool start`: it must not change the pool size


def _spawn_topup(ctx: Context, count: int) -> None:
    """Start `kr pool start count` detached, so the sessions warm while the claimed job runs."""
    # --profile and --region are options of each subcommand, so they go after `pool start N` (seen live: before
    # the subcommand the child failed with `invalid choice: 'dev'` and the pool was never refilled).
    argv = [sys.executable, "-m", "kiro_remote.cli", "pool", "start", str(count)]
    for flag in ("profile", "region"):
        value = getattr(ctx.cfg, flag, None)
        if isinstance(value, str) and value:
            argv += [f"--{flag}", value]
    kwargs: dict = {}
    if sys.platform == "win32":
        # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP: DETACHED_PROCESS gives every git/aws child its own console window
        kwargs["creationflags"] = 0x08000000 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    try:  # the child's output goes to a log: a broken profile or path is otherwise invisible
        log_path = config_dir() / "pool-topup.log"
        with contextlib.suppress(OSError):
            if log_path.stat().st_size > TOPUP_LOG_MAX:
                try:
                    log_path.write_bytes(b"")  # the log is for the latest failure only
                except OSError:  # held by a previous child or a viewer (Windows): move it aside instead
                    os.replace(log_path, log_path.with_name("pool-topup.log.old"))
        log = open(log_path, "ab")  # noqa: SIM115 - handed to the child, closed below
    except OSError:
        log = None
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log or subprocess.DEVNULL,
                         stderr=subprocess.STDOUT if log else subprocess.DEVNULL,
                         env={**os.environ, TOPUP_ENV: "1"}, **kwargs)
    finally:
        if log:
            log.close()


def topup(ctx: Context) -> int:
    """After a claim: start one detached background warm that refills the pool to its size. Never raises.
    Free sessions plus warm-ups already requested in the last TOPUP_WINDOW seconds count; the pool cap holds.
    Off with KR_POOL_TOPUP=0. Returns how many sessions were requested."""
    try:
        size = pool_size()
        if size <= 0 or not pool_topup_enabled():
            return 0
        stamp = _path().with_name("pool-topup.json")
        with file_lock(_path().with_suffix(".lock")):
            members, _ = _read()
            now = time.time()
            free = sum(1 for claimed in members.values() if now - claimed >= CLAIM_SECONDS)
            since, pending = now, 0
            try:
                data = json.loads(stamp.read_text(encoding="utf-8-sig"))
                if now - float(data["t"]) < TOPUP_WINDOW:
                    since, pending = float(data["t"]), int(data["n"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
            count = min(size - free - pending, MAX_POOL - len(members) - pending)
            if count <= 0:
                return 0
            _spawn_topup(ctx, count)  # the stamp counts a warm-up only when it really started
            atomic_write(stamp, json.dumps({"t": since, "n": pending + count}))
        return count
    except Exception:  # noqa: BLE001 - a missing refill only costs a cold start later
        return 0


def is_pooled(session_id: str) -> bool:
    return session_id in pool_ids()


# ------------------------------------------------------------------ commands


def _warm(ctx: Context, session_id: str, root, repo: dict, subdir, shared=None) -> None:
    """Run a trivial job that creates the exec workspace and syncs kr/.venv, and wait for it.
    The microVM boots in the background while the snapshot is built and uploaded (shared: one snapshot for
    all the sessions of one `kr pool start`)."""
    from . import commands as c

    remote = ctx.remote(session_id)
    job_id = c.new_job_id()
    waker = c._BackgroundWake(remote)
    try:
        c._import_changes(ctx, remote, root, job_id, repo, False, shared, waker.join)
        waker.join()  # a no-op when _import_changes already joined (its error is raised once)
    except BaseException:
        _join(waker.thread)  # no wake may race the stop cmd_pool_start does for a failed warm-up
        raise
    spec = {"mode": "exec", "command": WARM_COMMAND, "repo": repo, "subdir": None}
    c._start_recorded(ctx, remote, job_id, "exec", repo["slug"], "kr pool warm-up", spec)
    state = c.follow(remote, job_id)
    if c.exit_status(state) != 0:
        raise KrError(f"the warm-up job ended with {state}; see: kr logs {job_id[-4:]}")


def _live_members(ctx: Context) -> list[str]:
    """Pool sessions that may still be running. An entry leaves pool.json only when its session is stopped or
    unknown to state.json (a probably-ended or busy one stays: it may run a long job and `kr pool stop` must find it).
    The result is what counts against the pool limit."""
    state = State.load()
    _refuse_unreadable(state)
    records = {r.id: r for r in state.sessions if r.id not in state.stopped}
    now = time.time()
    members = pool_ids()
    live = [i for i in members if i in records
            and (probably_alive(records[i], ctx.cfg.idle_timeout, now) or is_busy(ctx, i, state.jobs))]
    forget(members - set(records))
    return live


def cmd_pool_start(ctx: Context, count: int) -> int:
    from . import commands as c
    from .gitlocal import repo_root

    if not 1 <= count <= MAX_POOL:
        raise KrError(f"N must be between 1 and {MAX_POOL}.")
    live = _live_members(ctx)
    if len(live) + count > MAX_POOL:
        raise KrError(f"The pool has {len(live)} session(s) and the limit is {MAX_POOL}; "
                      f"start at most {max(MAX_POOL - len(live), 0)} more or run: kr pool stop")
    root = repo_root()
    repo = c._exec_repo(ctx, root)
    ids = [new_session_id(ctx.cfg.developer) for _ in range(count)]
    for session_id in ids:
        ctx.state.track_session(session_id, "exec")
    ctx.state.save()
    if not os.environ.get(TOPUP_ENV):  # a top-up refills the pool; it does not resize it
        with contextlib.suppress(OSError):
            atomic_write(_size_path(), json.dumps({"size": min(len(live) + count, MAX_POOL)}))
    shared = c.SharedSnapshots(ctx, root, f"pool-{c.new_job_id()}")  # one snapshot for every session
    ctx.s3()  # create the client before the threads share the AWS session
    say(f"Starting and warming {count} session(s) in parallel (about 25 s each, longer for the first uv sync).")

    lock = threading.Lock()
    interrupted = threading.Event()
    added: set[str] = set()

    def one(session_id: str):
        """(warm-up error, stop error): both None when the session is in the pool."""
        try:
            _warm(ctx, session_id, root, repo, None, shared)
            with lock:
                if interrupted.is_set():
                    raise KrError("interrupted")
                add(session_id, repo["slug"])
                added.add(session_id)
            return None, None
        except Exception as error:  # noqa: BLE001 - one failure must not stop the others
            try:  # the warm-up error is what gets reported; a failed stop is reported next to it
                ctx.remote(session_id).stop()
            except Exception as stop_error:  # noqa: BLE001
                return error, stop_error
            return error, None

    workers = ThreadPoolExecutor(max_workers=count)
    try:
        outcomes = [future.result() for future in [workers.submit(one, session_id) for session_id in ids]]
    except KeyboardInterrupt:
        with lock:
            interrupted.set()
            keep = set(added)
        workers.shutdown(wait=False, cancel_futures=True)
        say("\nInterrupted: stopping the sessions that are not in the pool yet.")
        for session_id in ids:
            if session_id not in keep:
                _stop_unlisted(ctx, session_id)
        ctx.state.save()
        return 130
    workers.shutdown()
    failed = 0
    for session_id, (error, stop_error) in zip(ids, outcomes, strict=True):
        if error is None:
            say(f"...{session_id[-6:]}: ready")
            continue
        failed += 1
        say(f"...{session_id[-6:]}: FAILED: {error}")
        if stop_error is None or rejected_session_id(stop_error, session_id):
            ctx.state.forget_session(session_id)
        else:  # still running and billing: keep the record so kr sessions and kr stop --all find it
            say(f"Couldn't stop ...{session_id[-6:]}: {stop_error}\nRun: kr stop --session {session_id}")
    ctx.state.save()
    say(f"{count - failed} warm session(s) in the pool. Idle pool sessions bill until the idle timeout "
        f"({duration(ctx.cfg.idle_timeout)}) or `kr pool stop`.")
    return 1 if failed else 0


def _stop_unlisted(ctx: Context, session_id: str) -> None:
    """Stop a session that never made it into the pool. A failed stop keeps its record and says how to retry."""
    label = f"...{session_id[-6:]}"
    try:
        ctx.remote(session_id).stop()
    except Exception as error:  # noqa: BLE001 - report it and go on
        if not rejected_session_id(error, session_id):
            say(f"{label}: couldn't stop: {error}\nRun: kr stop --session {session_id}")
            return
    ctx.state.forget_session(session_id)
    say(f"{label}: stopped")


def _members(ctx: Context) -> list:
    state = State.load()
    _refuse_unreadable(state)
    ids = pool_ids()
    return [r for r in sorted(state.sessions, key=lambda r: r.started) if r.id in ids and r.id not in state.stopped]


def cmd_pool_status(ctx: Context) -> int:
    records = _members(ctx)
    if not records:
        say("The pool is empty. Start it with: kr pool start N")
        return 0
    now = time.time()
    jobs = State.load().jobs
    print(f"{'SESSION':<40} {'AGE':>6} {'IDLE':>6}  STATE")
    busy = parallel_map(lambda record: is_busy(ctx, record.id, jobs), records)
    for record, is_b in zip(records, busy):
        if is_b is not False:  # True, or an error while reading: busy
            label = "busy"
        elif not probably_alive(record, ctx.cfg.idle_timeout, now):
            label = "probably ended"
        else:
            label = "idle"
        print(f"{record.id:<40} {duration(now - record.started):>6} {duration(now - record.last_used):>6}  {label}")
    return 0


def cmd_pool_stop(ctx: Context) -> int:
    """Stop every session listed in pool.json, busy ones included (a running job ends with its session).
    The list is pool.json, not state.json: a damaged or trimmed state file must not leave sessions billing.
    An id is forgotten only after it was stopped, was rejected as malformed, or state.json says it ended."""
    ids = sorted(pool_ids())
    if not ids:
        say("The pool is empty.")
        return 0
    state = State.load()
    readable = not state._unreadable
    failed = 0
    for session_id in ids:
        label = f"...{session_id[-6:]}"
        if readable and session_id in state.stopped:
            say(f"{label}: already stopped")
        else:
            try:
                ctx.remote(session_id).stop()
            except Exception as error:  # noqa: BLE001 - report it and go on
                if not rejected_session_id(error, session_id):
                    failed += 1
                    say(f"{label}: FAILED to stop: {error}\nRun: kr stop --session {session_id}")
                    continue
            say(f"{label}: stopped")
        if readable:
            ctx.state.forget_session(session_id)
        forget([session_id])
    with contextlib.suppress(OSError):
        _size_path().unlink(missing_ok=True)
    if readable:
        ctx.state.save()
    return 1 if failed else 0
