"""Everyday commands: run, resume, exec, logs, status, fetch, attach, stop, sh."""

from __future__ import annotations

import base64
import calendar
import codecs
import concurrent.futures
import contextlib
import contextvars
import json
import math
import random
import re
import secrets
import shlex
import sys
import tarfile
import tempfile
import threading
import time
import uuid
import zlib
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError, ReadTimeoutError
from botocore.exceptions import ConnectionError as BotoConnectionError

from . import gitlocal
from .aws import (
    HEARTBEAT_STALE_SECONDS,
    NETWORK_HINT,
    QUICK_POLL_FIRST_SECONDS,
    job_prefix,
    login_hint,
    make_session,
    parallel_map,
    poll_delay,
    read_beat,
    read_exit_code,
)
from .config import (
    SESSION_MAX_SECONDS,
    STOPPED_EXIT,
    Config,
    JobRecord,
    KrError,
    State,
    claude_model,
    developer_engines,
    require_engine_set_up,
    resolve_engine,
    strip_urls,
)
from .flow import files_overlap, normalize_entry
from .gitlocal import (
    RepoSpec,
    detect_repo,
    github_remote_urls,
    parse_github,
    repo_root,
    repo_spec,
    snapshot_bundle,
)
from .output import say
from .pool import FAN_JOBS_PER_VM, fan_groups
from .remote import MAX_STDIN, Remote, _transient, _unreachable, new_session_id, parse_json_output
from .sessions import rejected_session_id, session_ended, within_lifetime

EXIT_MARKER = "__KR_EXIT__"  # runtimes before framed logs
BLOCK_MARKER = "__KR_BLK__"
END_MARKER = "__KR_END__"
KR_REMOTE = "/app/kr-remote"
_MAX_RECONNECTS = 20
_RECONNECT_BUDGET = 120.0  # seconds of failed reconnects in a row before follow gives up
_DENIED_CODES = frozenset({"AccessDenied", "AccessDeniedException", "UnauthorizedException", "UnrecognizedClientException",
                           "InvalidClientTokenId", "ExpiredToken", "ExpiredTokenException"})
_BACKOFF_BASE = 0.25  # seconds before the first retry of a dropped log stream
_BACKOFF_CAP = 8.0


def _backoff(attempt: int) -> None:
    """Sleep before reconnect number `attempt` (1-based): capped exponential delay with jitter."""
    delay = min(_BACKOFF_CAP, _BACKOFF_BASE * 2 ** (attempt - 1))
    time.sleep(delay * random.uniform(0.5, 1.0))


def new_job_id() -> str:
    return "j" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(3)


class Context:
    """Configuration, AWS session and local state for one kr invocation."""

    def __init__(self, profile: str | None = None, region: str | None = None):
        self.cfg = Config.load()
        self.boto = make_session(profile or self.cfg.profile, region or self.cfg.region)
        self.state = State.load()
        self._s3 = None
        # Decided before this command touches the state: a session it creates or claims now is not "known up"
        # (touch_session would make it look fresh, and the fast open would wait FAST_OPEN_TIMEOUT before waking).
        fresh = self.state.session_is_fresh(self.cfg.idle_timeout)
        self._known_up = self.state.session if fresh else None

    def remote(self, session_id: str) -> Remote:
        known_up = getattr(self, "_known_up", None)  # tests build a Context without __init__
        return Remote(self.boto, self.cfg.runtime_arn, session_id, bool(known_up) and session_id == known_up)

    def work_session(self, new: bool = False, mode: str = "run", repo: str | None = None,
                     hold: bool = False) -> Remote:
        """The current session for new jobs (one microVM shared by your jobs). mode is what starts it.

        repo is the repository slug (the pool prefers sessions warmed for it). When the current session has
        probably ended (not fresh) and runs no job of yours, a warm pool session replaces it. With hold, a
        claimed session stays claimed until the job is recorded (ctx.record) or pool.release_hold."""
        from . import pool  # an idle warm pool session first, a cold one only when none is free

        session = self.state.session if self.state.session and not new else None
        if session is not None and not self.state.session_is_fresh(self.cfg.idle_timeout):
            replaced = self._warm_replacement(session, mode, repo, hold)
            if replaced:
                say(f"The current session ...{session[-6:]} had gone idle; a warm session "
                    f"(...{replaced[-6:]}) replaced it.")
                session = replaced
        elif session is None:
            session = pool.claim(self, mode, repo, hold)
        session = session or new_session_id(self.cfg.developer)
        self.state.touch_session(session, mode)
        self.state.save()
        return self.remote(session)

    def _warm_replacement(self, current: str, mode: str, repo: str | None, hold: bool) -> str | None:
        """An idle pool session to use instead of a current session that is not fresh and runs no job of yours."""
        from . import pool

        try:
            if not pool.pool_ids() or pool.is_busy(self, current):
                return None
        except Exception:  # noqa: BLE001 - a pool problem keeps the current session
            return None
        return pool.claim(self, mode, repo, hold)

    @contextlib.contextmanager
    def tool_session(self, preferred: str | None = None):
        """A session for quick lookups. Reuses a live session; otherwise starts a
        short-lived one and stops it afterwards, so a lookup doesn't bill an idle hour."""
        fresh = self.state.session_is_fresh(self.cfg.idle_timeout)
        if preferred is None and fresh:
            preferred = self.state.session
        # A session running a job stays up without kr touching it, so kr's own idle time can't rule it out;
        # only the 8 hour cap does (the same rule as `kr sessions`).
        if preferred and (preferred == self.state.session and fresh
                          or within_lifetime(self.state, preferred, time.time())):
            yield self.remote(preferred)
            return
        temporary = self.remote(new_session_id(self.cfg.developer))
        self.state.track_session(temporary.session_id, "other")
        self.state.save()
        try:
            yield temporary
        finally:
            try:
                if temporary._woken:  # a session that never started has nothing to stop
                    temporary.stop()
            except Exception as error:  # noqa: BLE001 - a failed stop must not hide the lookup's result
                sid = temporary.session_id
                say(f"Couldn't end the short-lived session ...{sid[-6:]}: {error}\n"
                    f"It ends after the idle timeout, or run: kr stop --session {sid}")
            else:
                self.state.forget_session(temporary.session_id)
                with contextlib.suppress(Exception):  # only the local record is stale
                    self.state.save()

    def record(self, job_id: str, session: str, mode: str, repo: str | None, summary: str,
               engine: str = "kiro") -> None:
        self.state.add_job(JobRecord(id=job_id, session=session, mode=mode, repo=repo,
                                     summary=summary[:120], started=time.time(), engine=engine))
        self.state.save()
        from .pool import release_hold

        release_hold(session)  # the job is recorded: it now marks the session busy

    @contextlib.contextmanager
    def job_session(self, session_id: str):
        """The session a job ran in, for things on its local disk (workspace, conversation).

        Touching a session that has ended starts a new, empty microVM. That one is stopped again when the
        lookup fails, but only when the session is past the 8 hour cap and so cannot be running other jobs.
        A session that may still be up is never stopped here: kr cannot tell it from one holding jobs.
        """
        remote = self.remote(session_id)
        try:
            yield remote
        except KrError:
            if not within_lifetime(self.state, session_id, time.time()):
                with contextlib.suppress(Exception):
                    remote.stop()
            raise

    def s3(self):
        """One S3 client per Context (creating a client is slow); boto clients are thread safe."""
        with self.__dict__.setdefault("_s3_lock", threading.Lock()):
            if self.__dict__.get("_s3") is None:
                self._s3 = self.boto.client("s3")
            return self._s3


# ------------------------------------------------------------------ following output


class ExitFilter:
    """Prints job output and extracts the final `__KR_EXIT__ <code>` line.

    A job can print that text itself, so a marker line only counts when it is the last
    thing in the stream; if more output follows, it was ordinary output and is shown.
    """

    def __init__(self):
        self.tail = ""            # the current, unfinished line
        self.exit: str | None = None
        self.bytes_seen = 0       # bytes of job output printed so far (the reconnect offset)
        self._held: str | None = None
        self._mid_line = False    # part of the current line was already printed

    def feed(self, text: str) -> None:
        self.tail += text
        while (newline := self.tail.find("\n")) >= 0:
            line, self.tail = self.tail[:newline + 1], self.tail[newline + 1:]
            self._line(line)
        if self.tail and (self._mid_line or not EXIT_MARKER.startswith(self.tail[:len(EXIT_MARKER)])):
            self._write(self.tail)
            self.tail = ""
            self._mid_line = True

    def finish(self) -> None:
        """The stream ended: a marker still held back is the real exit status."""
        if self.tail and not self._mid_line and self.tail.startswith(EXIT_MARKER):
            self._flush_held()
            self._held, self.tail = self.tail, ""
        elif self.tail:
            self._write(self.tail)
            self.tail = ""
        if self._held is not None:
            self.exit = self._held[len(EXIT_MARKER):].strip()
            self._held = None

    def reset_for_reconnect(self) -> None:
        """Forget what hasn't been printed; the server resends it from bytes_seen."""
        self.tail = ""
        self._held = None

    def _line(self, line: str) -> None:
        mid, self._mid_line = self._mid_line, False
        if not mid and line.startswith(EXIT_MARKER):
            self._flush_held()
            self._held = line
            return
        self._write(line)

    def _flush_held(self) -> None:
        if self._held is not None:
            held, self._held = self._held, None
            self._emit(held)

    def _write(self, text: str) -> None:
        self._flush_held()
        self._emit(text)

    def _emit(self, text: str) -> None:
        self.bytes_seen += len(text.encode("utf-8"))
        sys.stdout.write(text)
        sys.stdout.flush()


class Desync(KrError):
    """Output was lost or damaged on the way; ask for it again."""


class FramedReader:
    """Reads `kr-remote logs --framed`: numbered, checksummed blocks, then an end line.

    A block is printed only after its offset and checksum check out, so a dropped
    connection can cost a re-request but never a gap, a repeat or a garbled line.
    """

    def __init__(self):
        self.position = 0          # bytes of job output printed so far (the reconnect offset)
        self.exit: str | None = None
        self.noise = ""            # anything else the command printed (errors), for diagnosis
        self._buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def restart(self) -> None:
        """Start a new connection: drop the unfinished line, keep what was verified."""
        self._buffer = ""

    def feed(self, text: str) -> None:
        self._buffer += text
        while (newline := self._buffer.find("\n")) >= 0:
            line, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
            self._line(line.rstrip("\r"))

    def _line(self, line: str) -> None:
        if line.startswith(BLOCK_MARKER + " "):
            parts = line.split(" ", 3)
            try:
                offset, crc = int(parts[1]), int(parts[2], 16)
                data = base64.b64decode(parts[3], validate=True)
            except (IndexError, ValueError):
                raise Desync("damaged output block") from None
            if offset != self.position or zlib.crc32(data) != crc:
                raise Desync("missing or damaged output block")
            sys.stdout.write(self._decoder.decode(data))
            sys.stdout.flush()
            self.position += len(data)
        elif line.startswith(END_MARKER + " "):
            parts = line.split()
            if len(parts) != 3 or parts[1] != str(self.position):
                raise Desync("output ended before all of it arrived")
            sys.stdout.write(self._decoder.decode(b"", final=True))  # a cut-off character at the very end
            sys.stdout.flush()
            self.exit = parts[2]
        elif len(self.noise) < 2000:
            self.noise += line + "\n"


def _hopeless(error: BaseException | None, offline: bool = True) -> KrError | None:
    """A KrError to stop with when retrying `error` (or what caused it) cannot succeed: no connection to AWS,
    an expired login, access denied. None for anything a new connection may fix. offline False leaves out the
    no-connection case (a stream that already delivered output may find the network back)."""
    seen = 0
    while error is not None and seen < 5:
        if isinstance(error, ClientError):
            if error.response.get("Error", {}).get("Code") in _DENIED_CODES:
                return KrError(strip_urls(str(error)))
        elif isinstance(error, BotoCoreError):
            if isinstance(error, BotoConnectionError) and not isinstance(error, ReadTimeoutError):
                if offline:
                    return KrError(strip_urls(NETWORK_HINT.format(error=error)))
            elif not isinstance(error, KrError):
                hint = login_hint(error, None)
                if hint and not isinstance(error, (HTTPClientError, ReadTimeoutError)):
                    return KrError(strip_urls(hint))
        elif not isinstance(error, KrError):
            hint = login_hint(error, None)
            if hint:
                return KrError(strip_urls(hint))
        error = error.__cause__
        seen += 1
    return None


def follow(remote: Remote, job_id: str, keep_following: bool = True, reader: FramedReader | None = None) -> str:
    """Stream a job's output until it ends. Returns its final state ("0", "1", "running", "stopped").

    A reader that already holds the first part of the output (from exec-run) continues from its position."""
    if reader is None:
        reader = FramedReader()
    elif reader.exit is not None:
        return reader.exit
    else:
        reader.restart()
    failures = 0
    failing_since: float | None = None
    while True:
        # After a dropped connection or lost output, continue from the last verified byte.
        before = reader.position
        command = f"{KR_REMOTE} logs {job_id} --framed --from {before}"
        command += " --follow" if keep_following else ""
        problem: KrError | None = None
        try:
            remote.run(command, on_text=reader.feed)
        except KrError as error:
            problem = error
        if reader.exit is not None:
            return reader.exit
        if "unrecognized arguments" in reader.noise:  # a runtime image from before framed logs
            return follow_legacy(remote, job_id, keep_following, reader.position)
        failures = 0 if reader.position > before else failures + 1
        if reader.position > before:
            failing_since = None
        elif failing_since is None:
            failing_since = time.monotonic()
        if reader.position == before and (stop := _hopeless(problem, offline=reader.position == 0)):
            raise stop from problem
        if failing_since is not None and time.monotonic() - failing_since > _RECONNECT_BUDGET:
            raise problem or KrError(f"Lost the output of job {job_id}. Check it with `kr logs {job_id}`.")
        if failures > _MAX_RECONNECTS:
            raise problem or KrError(f"Lost the output of job {job_id}. Check it with `kr logs {job_id}`.")
        if failures:
            _backoff(failures)
        reader.restart()


def follow_legacy(remote: Remote, job_id: str, keep_following: bool, start: int) -> str:
    """Stream output from a runtime that predates framed logs (no loss detection)."""
    flt = ExitFilter()
    flt.bytes_seen = start
    reconnects = 0
    while True:
        # After a dropped connection, continue from the bytes already printed.
        command = f"{KR_REMOTE} logs {job_id} --from {flt.bytes_seen}"
        command += " --follow" if keep_following else ""
        try:
            remote.run(command, on_text=flt.feed)
        except KrError:
            if not keep_following or reconnects >= _MAX_RECONNECTS:
                raise
            reconnects += 1
            _backoff(reconnects)
            flt.reset_for_reconnect()
            continue
        flt.finish()
        if flt.exit is None:
            raise KrError(f"Lost the output of job {job_id}. Check it with `kr logs {job_id}`.")
        return flt.exit


def exit_status(state: str) -> int:
    """Local exit code for a job state: its own code, 128+n for a negative (signal) code, STOPPED_EXIT (125) for
    a job whose session ended, else 1."""
    if state == "stopped":
        return STOPPED_EXIT
    try:
        code = int(state)
    except ValueError:
        return 1
    if code < 0:
        return 128 + min(-code, 127)
    return code if code <= 255 else 1  # a process exit status is 8 bits: 256 would reach the shell as 0


def watch_hint(job_id: str) -> str:
    return f"kr logs {job_id[-4:]}"


# ------------------------------------------------------------------ starting jobs


class StartRejected(KrError):
    """The runtime answered and said it did not start the job(s)."""


def _job_states(ctx: Context, remote: Remote, job_ids: list[str]) -> dict[str, str]:
    """Which of these jobs exist: "started", "absent" or "unknown", after a start call failed.

    Asks the session first (`kr-remote status`), which is authoritative. If that fails, looks for the
    job folders in S3 like `kr status` does; a folder proves the job started, but its absence does not
    prove anything because the copy lags, so it stays "unknown". If both fail everything is "unknown".
    """
    try:
        listing = remote.run_json(f"{KR_REMOTE} status")
        if isinstance(listing, list):
            known = {job.get("id") for job in listing if isinstance(job, dict)}
            return {job_id: "started" if job_id in known else "absent" for job_id in job_ids}
    except Exception:  # noqa: BLE001, S110 - the session just failed us once; try S3
        pass
    states = dict.fromkeys(job_ids, "unknown")
    try:
        s3 = ctx.s3()
        for job_id in job_ids:
            found = s3.list_objects_v2(Bucket=ctx.cfg.bucket, Prefix=job_prefix(ctx.cfg.developer, job_id),
                                       MaxKeys=1)
            if found.get("Contents"):
                states[job_id] = "started"
    except Exception:  # noqa: BLE001, S110
        pass
    return states


def _why(ctx: Context, error: BaseException) -> str:
    """The error as one plain sentence: the fix for an expired AWS login, else the error text."""
    return login_hint(error, ctx.cfg.profile) or str(error)


def _start_recorded(ctx: Context, remote: Remote, job_id: str, mode: str, repo: str | None,
                    summary: str, spec: dict, engine: str = "kiro") -> None:
    """Record the job, then start it. If the start call fails, check whether the job exists.

    A dropped connection can lose the answer of a start that went through, so the record comes first.
    A job that is confirmed absent is removed from the record again; one that cannot be confirmed
    stays, and the error says so. A job that exists despite the error is kept and the error is dropped.
    """
    ctx.record(job_id, remote.session_id, mode, repo, summary, engine)
    try:
        remote.run_json(f"{KR_REMOTE} start {job_id}", stdin=json.dumps(spec).encode())
    except Exception as error:  # noqa: BLE001 - _recover_start re-raises what it cannot excuse
        _recover_start(ctx, remote, job_id, error)


def _recover_start(ctx: Context, remote: Remote, job_id: str, error: Exception) -> None:
    """The start call of a recorded job failed: return if the job exists anyway, else raise `error`."""
    state = _job_states(ctx, remote, [job_id])[job_id]
    if state == "started":
        say(f"The start call failed ({error}), but job {job_id} is running.")
        return
    if state == "absent":
        ctx.state.discard_job(job_id)
        raise error
    raise KrError(f"{_why(ctx, error)}\nCouldn't tell whether job {job_id} started; it stays in `kr status` "
                  f"and `kr logs {job_id[-4:]}` shows whether it exists.") from error


# ------------------------------------------------------------------ run / resume


def resolve_repo(ctx: Context, repo_arg: str | None) -> RepoSpec:
    if repo_arg:
        parsed = parse_github(repo_arg)
        if not parsed:
            raise KrError(f"--repo must be owner/name or a GitHub URL, not {repo_arg!r}.")
        return repo_spec(*parsed, ctx.cfg.github_user)
    return detect_repo(ctx.cfg.github_user)


def require_prompt(prompt: str) -> None:
    if not prompt.strip():
        raise KrError("The prompt is empty. Say what you want the agent to do.")


ROLES = ("ceo", "board", "dev", "qa", "research", "ops")
ROLE_CHOICES = (*ROLES, "judge")  # judge is accepted and stored as board


def normalize_role(role: str | None) -> str | None:
    """The role as stored in spec.json: judge becomes board; None stays None (the office picks a default)."""
    if role is None:
        return None
    role = role.strip().lower()
    if role not in ROLE_CHOICES:
        raise KrError(f"Unknown role {role!r}. Use one of: {', '.join(ROLE_CHOICES)}.")
    return "board" if role == "judge" else role


def engine_and_model(engine: str | None, model: str | None, cfg: Config | None = None) -> tuple[str, str | None]:
    """The engine to use (--engine, else KR_ENGINE, else the saved default) and --model checked for it.
    For claude the model becomes the full id; for kiro it is passed on unchanged. With cfg, an engine the
    developer did not set up is refused here, on the laptop."""
    engine = resolve_engine(engine)
    if cfg is not None:
        require_engine_set_up(cfg, engine)
    return engine, claude_model(model) if engine == "claude" else model


DEFAULT_JOB_MAX_USD = 20  # the stack's JobMaxUsd default


def _max_usd_key(max_usd: float | None, engine: str) -> dict:
    """spec.json gets max_usd (the per-job Claude budget, KR_CLAUDE_MAX_USD in the runtime) only when asked for."""
    if max_usd is None:
        return {}
    if engine != "claude":
        raise KrError("--max-usd only applies to the claude engine (Claude Code has the budget flag; Kiro has none).")
    if isinstance(max_usd, bool) or not isinstance(max_usd, (int, float)) or not math.isfinite(max_usd) or max_usd <= 0:
        raise KrError(f"--max-usd must be a number above 0, got {max_usd!r}.")
    return {"max_usd": max_usd}


def _engine_key(engine: str) -> dict:
    """spec.json gets an engine key only for claude, so kiro jobs look exactly as before."""
    return {"engine": engine} if engine == "claude" else {}


def cmd_run(ctx: Context, prompt: str, repo_arg: str | None, base: str | None, model: str | None,
            background: bool, new_session: bool, protect_tests: bool = False, role: str | None = None,
            engine: str | None = None, max_usd: float | None = None) -> int:
    return _run_job(ctx, prompt, repo_arg, base, model, background, new_session, protect_tests, role,
                    engine=engine, offer=True, max_usd=max_usd)[0]


def _run_job(ctx: Context, prompt: str, repo_arg: str | None, base: str | None, model: str | None,
             background: bool, new_session: bool, protect_tests: bool = False,
             role: str | None = None, batch: str | None = None, engine: str | None = None,
             offer: bool = False, max_usd: float | None = None) -> tuple[int, str]:
    """cmd_run, also returning the id of the job it created (state.jobs[-1] can be another process's)."""
    require_prompt(prompt)
    role = normalize_role(role)
    engine, model = engine_and_model(engine, model, ctx.cfg)
    budget = _max_usd_key(max_usd, engine)
    repo = resolve_repo(ctx, repo_arg)
    remote = ctx.work_session(new_session, "run", repo.slug, hold=True)
    try:
        job_id = new_job_id()
        spec = {"mode": "run", "prompt": prompt, "repo": repo.to_json(), "base": base, "model": model,
                "protect_tests": protect_tests, **_engine_key(engine), **budget}
        if role:
            spec["role"] = role
        if batch:
            spec["batch"] = batch
        say(f"Starting job {job_id} on {repo.slug} (session ...{remote.session_id[-6:]})")
        # Recorded first (the first call on a new session boots a microVM and can time out after the job was
        # accepted); a start the runtime rejects is taken out of the record again.
        _start_recorded(ctx, remote, job_id, "run", repo.slug, prompt, spec, engine)
    finally:
        _release_hold(remote.session_id)
    return _after_start(ctx, remote, job_id, background, follow_up=True, engine=engine, offer=offer), job_id


def _release_hold(session_id: str) -> None:
    from .pool import release_hold

    release_hold(session_id)


DEFAULT_MAX_FAN_JOBS = 8


_FAN_ROLE_PREFIX = re.compile(r"^(" + "|".join(ROLE_CHOICES) + r"):\s*", re.IGNORECASE)


def decode_prompt_bytes(raw: bytes, label: str) -> str:
    """Prompt text from bytes: UTF-8 (a byte order mark is dropped) or UTF-16 with a byte order mark, which
    Windows PowerShell 5.1 writes for `>` and `Out-File`. Anything else asks for UTF-8."""
    try:
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return raw.decode("utf-16")
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise KrError(f"{label} is not valid UTF-8 text ({error.reason}). Save it as UTF-8 and try again "
                      "(in PowerShell: `Set-Content -Encoding utf8`).") from error


def _read_stdin_text() -> str:
    """Standard input as text. Only stdout and stderr are switched to UTF-8 on Windows, so stdin is read
    as bytes (the console code page would garble non-ASCII prompts); see decode_prompt_bytes."""
    raw = getattr(sys.stdin, "buffer", None)
    if raw is None:
        return sys.stdin.read().lstrip("\ufeff")
    return decode_prompt_bytes(raw.read(), "The input")


_FAN_FILES_TAG = re.compile(r"^\[files:([^\]]*)\]\s*", re.IGNORECASE)


def read_fan_lines(prompt_file: str, max_jobs: int) -> list[tuple[str | None, tuple[str, ...], str]]:
    """One (role, files, prompt) per line.

    A line may start with '<role>:' to set its role, then with '[files: a, b]' to declare the files or
    folders its prompt may edit. Both prefixes are stripped; files is () when the line declares none.

    Refuses an unreadable or empty file, a blank line, an empty or invalid [files: ...] list, or more
    than max_jobs prompts.
    """
    if max_jobs < 1:
        raise KrError("--max-jobs must be at least 1.")
    try:
        # utf-8-sig drops the byte order mark that Windows PowerShell 5.1 writes with Set-Content -Encoding utf8.
        text = (_read_stdin_text() if prompt_file == "-"
                else decode_prompt_bytes(Path(prompt_file).read_bytes(), prompt_file))
    except OSError as error:
        raise KrError(f"Can't read {prompt_file}: {error}") from error
    lines = text.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()  # a trailing blank line (an editor's final newline, a here-string) is not a prompt
    if not lines:
        raise KrError(f"{prompt_file} has no prompts. Put one prompt per line.")
    entries: list[tuple[str | None, tuple[str, ...], str]] = []
    for number, line in enumerate(lines, 1):
        line = line.strip()
        match = _FAN_ROLE_PREFIX.match(line)
        role = normalize_role(match.group(1)) if match else None
        prompt = line[match.end():].strip() if match else line
        files: tuple[str, ...] = ()
        tag = _FAN_FILES_TAG.match(prompt)
        if tag:
            files = tuple(item.strip() for item in tag.group(1).split(",") if item.strip())
            prompt = prompt[tag.end():].strip()
            if not files:
                raise KrError(f"{prompt_file}, line {number}: [files: ...] lists no file. "
                              "Name the files or folders this prompt may edit, or remove the tag.")
            for entry in files:
                if normalize_entry(entry) is None:
                    raise KrError(f"{prompt_file}, line {number}: {entry!r} in [files: ...] must be a path "
                                  "relative to the repository, without '..'.")
        if not prompt:
            raise KrError(f"{prompt_file}, line {number}: the prompt is empty. Remove the blank line.")
        entries.append((role, files, prompt))
    if len(lines) > max_jobs:
        raise KrError(f"{prompt_file} has {len(lines)} prompts, over the limit of {max_jobs}. "
                      f"Each job uses the shared session's CPU and AI usage (Kiro credits for kiro; Bedrock usage billed to the AWS account for claude). Raise it with --max-jobs N.")
    return entries


def fan_overlaps(entries: list[tuple[str | None, tuple[str, ...], str]]) -> list[str]:
    """One message per pair of lines whose declared files can name the same file. Lines that declare
    no files are not checked."""
    found: list[str] = []
    for first in range(len(entries)):
        for second in range(first + 1, len(entries)):
            clashes = [(a, b) for a in entries[first][1] for b in entries[second][1] if files_overlap(a, b)]
            if clashes:
                found.append(f"line {first + 1} and line {second + 1}: "
                             + ", ".join(f"{a!r} overlaps {b!r}" for a, b in clashes))
    return found


def fan_prompt(prompt: str, files: tuple[str, ...]) -> str:
    """The prompt, with a sentence that limits the agent to its declared files."""
    if not files:
        return prompt
    return (f"{prompt}\n\nYou own only these paths: {', '.join(files)}. Edit only these paths and do not "
            "change any other file; other agents are editing the rest of the repository at the same time.")


def read_fan_entries(prompt_file: str, max_jobs: int) -> list[tuple[str | None, str]]:
    """One (role, prompt) per line, as read_fan_lines gives them without the declared files."""
    return [(role, prompt) for role, _, prompt in read_fan_lines(prompt_file, max_jobs)]


def read_fan_prompts(prompt_file: str, max_jobs: int) -> list[str]:
    """The prompts of read_fan_entries, without their roles."""
    return [prompt for _, prompt in read_fan_entries(prompt_file, max_jobs)]


def _start_many_unsupported(rc: int, out: str) -> bool:
    """True when an older runtime image rejected `start-many` as an unknown subcommand (argparse exit 2)."""
    return rc == 2 and "invalid choice" in out and "start-many" in out


def _start_many(remote: Remote, jobs: list[tuple[str, dict]]) -> list[dict] | None:
    """Start all jobs with one `kr-remote start-many` call.

    Returns one result per job ({"job", "ok"} plus "reason" and "error" on failure), or None when
    the runtime image has no start-many or the specs are too big for one call; the caller then
    starts the jobs one by one.
    """
    payload = json.dumps([{"job": job_id, "spec": spec} for job_id, spec in jobs]).encode()
    if len(payload) > MAX_STDIN:
        return None
    rc, out = remote.run(f"{KR_REMOTE} start-many", stdin=payload)
    if _start_many_unsupported(rc, out):
        return None
    text = out.strip()
    data = parse_json_output(text)
    if isinstance(data, dict) and data.get("ok") is False and data.get("error"):
        raise StartRejected(data["error"])
    try:
        by_id = {item["job"]: item for item in data["results"]}
        return [by_id[job_id] for job_id, _ in jobs]
    except (KeyError, TypeError):
        raise KrError(f"Unexpected output from the runtime (exit {rc}):\n{text[-2000:]}") from None


def cmd_fan(ctx: Context, prompt_file: str, repo_arg: str | None, base: str | None, model: str | None,
            new_session: bool, max_jobs: int = DEFAULT_MAX_FAN_JOBS,
            protect_tests: bool = False, role: str | None = None, stop_when_done: bool = False,
            timeout_minutes: float | None = None, allow_overlap: bool = False,
            engine: str | None = None, max_usd: float | None = None, _session: str | None = None,
            _indexes: list[int] | None = None, _ready: threading.Event | None = None,
            wait: bool = False, report: bool = False, tail: int = 20,
            _started_out: list[str] | None = None) -> int:
    """Start one background job per prompt line, all with the same repo and base.

    With --new-session and idle warm pool sessions, the jobs are spread over them (round robin, at most
    pool.FAN_JOBS_PER_VM per session) instead of all going to one microVM; groups without an idle pool
    session get a new session id, so every group has its own microVM and the cold starts run in parallel.
    _session and _indexes are the spread's own calls: one session and the prompt lines it takes. _ready is
    set once the jobs are started (before any --stop-when-done wait). _started_out collects the started job
    ids for the spread, which waits once for all groups in the main thread.

    Wakes the session once and starts every job in a single `kr-remote start-many` call. A runtime
    image without that command gets one `kr run` per prompt instead.

    With stop_when_done, waits for the jobs it started (exit_code files in S3, no session needed) and
    then stops the session, unless another job of yours still runs on it.
    """
    if wait and stop_when_done:
        raise KrError("--wait and --stop-when-done both wait for the jobs; use one (--stop-when-done also stops the session).")
    if timeout_minutes is not None and not stop_when_done and not wait:
        raise KrError("--timeout only applies together with --stop-when-done or --wait.")
    if timeout_minutes is not None and not (math.isfinite(timeout_minutes) and timeout_minutes > 0):
        raise KrError("--timeout must be more than 0 minutes.")
    default_role = normalize_role(role)
    engine, model = engine_and_model(engine, model, ctx.cfg)
    budget = _max_usd_key(max_usd, engine)
    lines = read_fan_lines(prompt_file, max_jobs)
    overlaps = fan_overlaps(lines)
    if overlaps and not allow_overlap:
        raise KrError("Nothing was started: these prompts declare overlapping files.\n  " + "\n  ".join(overlaps)
                      + "\nGive each prompt its own files, or pass --allow-overlap to start them anyway.")
    entries = [(line_role or default_role, fan_prompt(prompt, files)) for line_role, files, prompt in lines]
    prompts = [prompt for _, prompt in entries]
    repo = resolve_repo(ctx, repo_arg)  # validate everything before anything starts
    if engine == "claude" and _indexes is None:  # once, for the whole fan
        cap = max_usd if max_usd is not None else DEFAULT_JOB_MAX_USD
        say(f"Worst case: {len(entries)} jobs x ${cap:g} per job = ${len(entries) * cap:,.2f} of Claude spend"
            + ("" if max_usd is not None else " (the stack's default cap, JobMaxUsd; lower it with --max-usd)") + ".")
    if not new_session and _session is None and len(entries) > FAN_JOBS_PER_VM:
        say(f"Hint: {len(entries)} jobs on one microVM share its CPUs and memory. --new-session spreads them "
            f"(at most {FAN_JOBS_PER_VM} per VM); for one test suite, kr shard splits it over several microVMs.")
    if new_session and _session is None:
        groups = fan_groups(ctx, len(entries), repo.slug)
        needed = -(-len(entries) // FAN_JOBS_PER_VM)
        if needed > 1 and len(groups) < needed:
            groups = _fan_fill(ctx, groups, len(entries), needed)
        if len(groups) > 1:
            return _fan_spread(ctx, groups, {
                "prompt_file": prompt_file, "repo_arg": repo_arg, "base": base, "model": model, "new_session": True,
                "max_jobs": max_jobs, "protect_tests": protect_tests, "role": role, "stop_when_done": stop_when_done,
                "timeout_minutes": timeout_minutes, "allow_overlap": allow_overlap, "engine": engine,
                "max_usd": max_usd, "wait": wait, "report": report, "tail": tail})
        _session = groups[0][0] if groups else None
    if _indexes is not None:
        entries = [entries[i] for i in _indexes]
        prompts = [prompt for _, prompt in entries]
    if _session:
        ctx.state.touch_session(_session, "fan")
        ctx.state.save()
    if _session:
        with _REMOTE_LOCK:  # the spread's threads share one boto session
            remote = ctx.remote(_session)
    else:
        remote = ctx.work_session(new_session, "fan", repo.slug, hold=True)
    ids = [new_job_id() for _ in entries]
    batch = f"fan {ids[0][-6:]}"  # kr office groups the jobs of one fan by this label
    jobs = [(job_id, {"mode": "run", "prompt": prompt, "repo": repo.to_json(), "base": base,
                      "model": model, "protect_tests": protect_tests, **({"role": job_role} if job_role else {}),
                      "batch": batch, **_engine_key(engine), **budget})
            for job_id, (job_role, prompt) in zip(ids, entries)]
    started: list[str] = []
    failures: list[str] = []
    unconfirmed: list[str] = []
    problem: KrError | None = None
    interrupted = False
    starting = False  # True once the runtime may have started jobs
    try:
        remote.wake()
        starting = True
        results: list[dict] | None
        one_by_one = False
        try:
            results = _start_many(remote, jobs)
        except StartRejected as error:
            # The runtime answered: nothing was started, so nothing is recorded.
            raise KrError(f"Nothing was started: {error}") from None
        except Exception as error:
            states = _job_states(ctx, remote, [job_id for job_id, _ in jobs])
            if all(state == "absent" for state in states.values()) and "Couldn't start the command" in str(error):
                say("Starting all jobs in one call timed out and none exists; starting them one at a time.")
                results, one_by_one = None, True
            else:
                for job_id, spec in jobs:
                    if states[job_id] == "absent":
                        failures.append(f"{job_id}: not started ({spec['prompt'][:40]!r})")
                        continue
                    sure = states[job_id] == "started"
                    ctx.record(job_id, remote.session_id, "run", repo.slug,
                               spec["prompt"] if sure else "[unconfirmed] " + spec["prompt"], engine)
                    (started if sure else unconfirmed).append(job_id)
                if not started and not unconfirmed:
                    raise KrError(f"Nothing was started: {error}") from error
                problem = KrError(f"The start call failed ({error}). {len(started)} job(s) are running; "
                                  f"{len(unconfirmed)} could not be confirmed (recorded as unconfirmed, check "
                                  "`kr status`).")
                results = []
        if results is None and one_by_one:
            for job_id, spec in jobs:
                try:
                    _start_recorded(ctx, remote, job_id, "run", repo.slug, spec["prompt"], spec, engine)
                    say(f"Started job {job_id} on {repo.slug} (session ...{remote.session_id[-6:]})")
                    started.append(job_id)
                except KrError as error:
                    failures.append(f"{job_id}: {error}")
        elif results is None:
            for job_role, prompt in entries:
                # The session was opened above; the fallback jobs must not open another one.
                try:
                    _, job_id = _run_job(ctx, prompt, repo_arg, base, model, True, False, protect_tests, job_role, batch,
                                        engine, max_usd=max_usd)
                except KrError as error:
                    failures.append(f"{prompt[:40]!r}: {error}")
                    continue
                started.append(job_id)
        else:
            for (job_id, spec), result in zip(jobs, results):
                if result.get("ok"):
                    say(f"Starting job {job_id} on {repo.slug} (session ...{remote.session_id[-6:]})")
                    ctx.record(job_id, remote.session_id, "run", repo.slug, spec["prompt"], engine)
                    started.append(job_id)
                else:
                    failures.append(f"{job_id}: {result.get('error') or result.get('reason') or 'unknown error'}")
    except KeyboardInterrupt:
        # Jobs the runtime already started must stay findable: ask it which ones exist and record them.
        interrupted = True
        say("\nInterrupted.")
        if starting:
            _record_started_after_interrupt(ctx, remote, repo.slug, jobs, started, unconfirmed)
    finally:
        _release_hold(remote.session_id)  # the jobs are recorded (or not started): the claim need not be renewed
        if started or unconfirmed:
            say(f"Started {len(started)} of {len(prompts)} jobs:")
            for job_id in started:
                say(f"  {job_id}")
            for job_id in unconfirmed:
                say(f"  {job_id} (unconfirmed)")
            say("Watch them with: kr status, kr logs JOB")
            if stop_when_done:
                say("kr waits for these jobs and then stops the session (Ctrl+C stops waiting; the session keeps running).")
            else:
                say("These jobs keep the session running (and billing). When they finish: kr stop")
    if _ready is not None:
        _ready.set()
    if interrupted:
        say("Jobs that did start keep running (check `kr status`). End the session with: "
            f"kr stop --session {remote.session_id}")
        return 130
    code = 0
    if stop_when_done:
        if not started and not unconfirmed:
            say(f"No job started, so there is nothing to wait for. If the session is not needed: "
                f"kr stop --session {remote.session_id}")
        elif unconfirmed:
            say(f"Not stopping the session automatically: {len(unconfirmed)} job(s) could not be confirmed. "
                f"When they have finished: kr stop --session {remote.session_id}")
        else:
            code = _stop_when_done(ctx, remote, started,
                                   FAN_TIMEOUT_MINUTES if timeout_minutes is None else timeout_minutes)
    if _started_out is not None:
        _started_out.extend(started)
    elif wait and started:
        from .wait import cmd_wait

        code = cmd_wait(ctx, started, timeout_minutes, report=report, tail=tail)
    if problem:
        raise problem
    if failures:
        raise KrError(f"{len(failures)} of {len(prompts)} jobs did not start:\n  " + "\n  ".join(failures))
    return code


_REMOTE_LOCK = threading.Lock()


def _fan_fill(ctx: Context, groups: list[tuple[str, list[int]]], count: int, needed: int) -> list[tuple[str, list[int]]]:
    """Groups for count jobs over `needed` microVMs: the claimed pool sessions first, a new session id for
    every missing one (its cold start runs in parallel with the others). Round robin over the jobs."""
    sessions = [session for session, _ in groups]
    sessions += [new_session_id(ctx.cfg.developer) for _ in range(needed - len(sessions))]
    say(f"{needed - len(groups)} of {needed} microVMs start cold (idle pool sessions: {len(groups)}); "
        f"they start in parallel. `kr pool start {needed - len(groups)}` makes the next fan faster.")
    result: list[tuple[str, list[int]]] = [(session, []) for session in sessions]
    for index in range(count):
        result[index % needed][1].append(index)
    return result


class _LockedState:
    """ctx.state for the spread's threads: every method (add_job, touch_session, save, ...) runs under one
    lock, so a save never overlaps another thread's change and no thread's records are lost."""

    def __init__(self, state):
        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "_lock", threading.RLock())

    def __getattr__(self, name):
        value = getattr(self._state, name)
        if not callable(value):
            return value
        lock = self._lock

        def locked(*args, **kwargs):
            with lock:
                return value(*args, **kwargs)
        return locked

    def __setattr__(self, name, value):
        with self._lock:
            setattr(self._state, name, value)


def _fan_spread(ctx: Context, groups: list[tuple[str, list[int]]], kwargs: dict) -> int:
    """Run one fan per session in parallel threads, each with its share of the prompt lines."""
    say(f"Spreading {sum(len(i) for _, i in groups)} job(s) over {len(groups)} sessions, one microVM each "
        f"(at most {FAN_JOBS_PER_VM} per session).")
    results: list[tuple[int, str | None]] = [(0, None)] * len(groups)
    ready = [threading.Event() for _ in groups]
    kwargs = dict(kwargs)
    wait = bool(kwargs.pop("wait", False))  # one wait for all groups, in the main thread, after the join
    report, tail = kwargs.pop("report", False), kwargs.pop("tail", 20)
    started: list[str] = []
    started_lock = threading.Lock()

    class _Sink(list):
        def extend(self, items):
            with started_lock:
                started.extend(items)

    def run(slot: int) -> None:
        session, indexes = groups[slot]
        try:
            results[slot] = (cmd_fan(ctx, _session=session, _indexes=indexes, _ready=ready[slot],
                                       _started_out=_Sink(), **kwargs), None)
        except KrError as error:
            results[slot] = (0, str(error))
        except BaseException as error:  # noqa: BLE001 - a thread must report, not vanish
            results[slot] = (0, f"{type(error).__name__}: {error}")
        finally:
            ready[slot].set()

    real_state = ctx.state
    ctx.state = _LockedState(real_state)
    threads = [threading.Thread(target=run, args=(slot,), daemon=True) for slot in range(len(groups))]
    interrupted = False
    try:
        for thread in threads:
            thread.start()
        try:
            for thread in threads:
                while thread.is_alive():
                    thread.join(0.2)
        except KeyboardInterrupt:
            interrupted = True
            say("\nInterrupted. Waiting for the jobs being started to be recorded (Ctrl+C again to give up).")
            for event in ready:  # the start phase only: a --stop-when-done wait is abandoned
                while not event.wait(0.2):
                    pass
    finally:
        ctx.state = real_state
        for session, _ in groups:  # a group that never ran (Ctrl+C) must not stay claimed
            _release_hold(session)
    if interrupted:
        return 130
    codes = [code for code, _ in results]
    if wait and started:
        from .wait import cmd_wait

        codes.append(cmd_wait(ctx, started, kwargs.get("timeout_minutes"), report=report, tail=tail))
    problems = [problem for _, problem in results if problem]
    if problems:
        raise KrError("\n".join(problems))
    return 1 if 1 in codes else max(codes)  # a failed job (1) is not hidden by a stopped group (125)


def _record_started_after_interrupt(ctx: Context, remote: Remote, slug: str, jobs: list[tuple[str, dict]],
                                    started: list[str], unconfirmed: list[str]) -> None:
    """Ctrl+C while starting: record every job that may exist. A second Ctrl+C skips the lookup, and
    then every job not yet recorded counts as unconfirmed."""
    known = set(started) | set(unconfirmed)
    open_ids = [job_id for job_id, _ in jobs if job_id not in known]
    try:
        states = _job_states(ctx, remote, open_ids)
    except KeyboardInterrupt:
        states = dict.fromkeys(open_ids, "unknown")
    recorded = {job.id for job in ctx.state.jobs}
    for job_id, spec in jobs:
        if job_id in known or (states.get(job_id) == "absent" and job_id not in recorded):
            continue
        sure = states.get(job_id) == "started"
        if job_id not in recorded:
            ctx.record(job_id, remote.session_id, "run", slug, spec["prompt"] if sure else "[unconfirmed] " + spec["prompt"])
        (started if sure else unconfirmed).append(job_id)


FAN_TIMEOUT_MINUTES = 7 * 60 + 30  # the default job time limit (JobTimeoutSeconds, 27000 s)
FAN_POLL_SECONDS = 3  # longest wait between polls; the first ones are shorter (poll_delay)
FAN_GRACE_SECONDS = 20  # used when S3 gives no exit_code time; else the wait runs to LOG_SETTLE_WINDOW after it
FAN_DEAD_SECONDS = 10 * HEARTBEAT_STALE_SECONDS  # no exit_code and no heartbeat for this long: the job is dead
FAN_MAX_READ_ERRORS = 5  # consecutive polls that fail to read S3 before kr stops waiting


def _exit_code(ctx: Context, job_id: str) -> str | None:
    """The job's exit_code from S3 (the same read `kr status` uses), or None while there is none. S3 errors are raised."""
    s3, bucket = ctx.s3(), ctx.cfg.bucket
    return read_exit_code(lambda key: (_s3_text(s3, bucket, key), None), job_prefix(ctx.cfg.developer, job_id))[0] or None


def _heartbeat_stale(ctx: Context, job_id: str, started: float) -> bool:
    """True when a job without exit_code has shown no heartbeat for FAN_DEAD_SECONDS (the `kr status` "stale"
    rule, with a longer limit because the S3 copy lags). started is when kr recorded the job; a job with no
    heartbeat yet counts from then. S3 errors are raised."""
    now = time.time()
    if started and now - started < FAN_DEAD_SECONDS:
        return False
    s3, bucket = ctx.s3(), ctx.cfg.bucket
    beat = read_beat(lambda key: _s3_text(s3, bucket, key), job_prefix(ctx.cfg.developer, job_id)) or 0
    reference = beat or started
    return bool(reference) and now - reference >= FAN_DEAD_SECONDS


def session_job_states(remote: Remote) -> dict[str, str]:
    """job id -> state ("running", "stopped", "finished:N") from the live session (`kr-remote status`), which
    reads the runtime's own disk and so is not delayed like the S3 copy. {} when the session cannot be reached
    or answers something else: callers then keep the S3 rule. The listing covers the newest jobs only, so a
    job missing from it is unknown, not dead."""
    try:
        listing = remote.run_json(f"{KR_REMOTE} status")
    except Exception:  # noqa: BLE001 - unreachable session: the S3 rule decides
        return {}
    if not isinstance(listing, list):
        return {}
    return {job["id"]: str(job.get("state")) for job in listing
            if isinstance(job, dict) and isinstance(job.get("id"), str)}


class SessionStates:
    """session_job_states(remote), asked at most once (on first use), for one pass over the jobs."""

    def __init__(self, remote: Remote):
        self.remote = remote
        self._states: dict[str, str] | None = None

    def get(self) -> dict[str, str]:
        if self._states is None:
            self._states = session_job_states(self.remote)
        return self._states


def looks_dead(ctx: Context, states: SessionStates | None, job_id: str, started: float) -> bool:
    """_heartbeat_stale, confirmed through the live session when it is reachable: a job the session reports as
    running (or finished, whose exit_code is still on its way to S3) is not dead however old its S3 heartbeat
    is. states None means no session to ask. S3 errors are raised."""
    if not _heartbeat_stale(ctx, job_id, started):
        return False
    if states is None:
        return True
    state = states.get().get(job_id)
    return state is None or state == "stopped"


def _grace_seconds(ctx: Context, job_ids: list[str]) -> float:
    """How long to wait before stopping: the log is synced separately from exit_code, so wait until
    LOG_SETTLE_WINDOW after the newest exit_code (FAN_GRACE_SECONDS when S3 gives no time). A job with
    output-final.log in S3 has its whole log there and needs no wait."""
    newest = 0.0
    waiting = 0  # jobs whose final log is not in S3 yet
    try:
        s3, bucket = ctx.s3(), ctx.cfg.bucket

        def check(job_id: str) -> float | None:
            """None when the job's log is complete in S3, else the time of its exit code (0.0 when unknown)."""
            prefix = job_prefix(ctx.cfg.developer, job_id)
            if _s3_exists(s3, bucket, prefix + "output-final.log"):
                return None  # the runtime puts output-final.log before the exit code: this log is complete
            return read_exit_code(lambda key: _s3_get(s3, bucket, key), prefix)[1] or 0.0

        for result in parallel_map(check, job_ids):
            if isinstance(result, BaseException):
                raise result
            if result is not None:
                waiting += 1
                newest = max(newest, result)
    except (BotoCoreError, ClientError):
        newest, waiting = 0.0, len(job_ids)
    if not waiting:
        return 0.0
    if not newest:
        return FAN_GRACE_SECONDS
    return min(max(LOG_SETTLE_WINDOW - (time.time() - newest), 0.0), LOG_SETTLE_WINDOW)


def _leave_running(session_id: str, why: str) -> None:
    say(f"{why} The session keeps running (and billing). Stop it with: kr stop --session {session_id}")


def _stop_when_done(ctx: Context, remote: Remote, job_ids: list[str], timeout_minutes: float) -> int:
    """Wait for these jobs, then stop their session. Returns kr's exit code.

    Leaves the session running (and says how to stop it) on Ctrl+C, on timeout, when S3 can't be read
    repeatedly, when another job of this machine on the same session has not finished, and when the stop fails.
    Only this session is ever stopped.
    """
    sid = remote.session_id
    pending = list(job_ids)
    dead: list[str] = []
    failed: list[str] = []
    failed_ids: list[str] = []
    began = {job.id: job.started for job in ctx.state.jobs}
    suspects: set[str] = set()  # looked dead on the last pass; dead only when the next pass agrees
    deadline = time.monotonic() + timeout_minutes * 60
    errors = 0
    polls = 0
    hinted: set[str] = set()

    def hint_unavailable() -> None:  # one hint per failed job whose engine stopped it, on every way out
        for job_id in dict.fromkeys(failed_ids):
            if job_id not in hinted and (record := engine_unavailable(ctx, job_id)):
                hinted.add(job_id)
                print_handoff_hint(job_id, record, ctx.cfg)

    say(f"Waiting for {len(pending)} job(s); checking S3 every 1 to {FAN_POLL_SECONDS} s, for up to "
        f"{timeout_minutes:g} min.")
    try:
        while pending:
            try:
                # Merge into failed/dead only after the whole pass: a failed read re-runs the pass.
                alive, new_failed, new_dead = [], [], []
                states = SessionStates(remote)  # asks the session once per pass, and only if a job looks stale
                codes = parallel_map(lambda j: _exit_code(ctx, j), pending)  # one read per job, in parallel
                for job_id, code in zip(pending, codes):
                    if time.monotonic() >= deadline:
                        alive.append(job_id)
                        continue
                    if isinstance(code, Exception):
                        raise code
                    if code is not None:
                        if exit_status(code) != 0:
                            new_failed.append(f"{job_id[-4:]} (exit {code})")
                            failed_ids.append(job_id)
                        continue
                    stale = looks_dead(ctx, states, job_id, began.get(job_id, 0.0))
                    if not stale:
                        suspects.discard(job_id)
                        alive.append(job_id)
                    elif job_id not in suspects:
                        suspects.add(job_id)  # the S3 copy can lag: look once more after the next poll
                        alive.append(job_id)
                    else:
                        new_dead.append(job_id)
                        say(f"Job {job_id[-4:]} has no exit code and no heartbeat for {FAN_DEAD_SECONDS // 60} min; "
                            "it looks dead, so kr stops waiting for it.")
                pending = alive
                failed += new_failed
                dead += new_dead
                errors = 0
            except (BotoCoreError, ClientError) as error:
                errors += 1
                say(f"Couldn't read job state from S3 ({error}).")
                if errors >= FAN_MAX_READ_ERRORS:
                    hint_unavailable()
                    _leave_running(sid, f"Gave up after {errors} failed reads.")
                    return 1
            if not pending:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                hint_unavailable()
                _leave_running(sid, f"Timed out after {timeout_minutes:g} min with {len(pending)} job(s) not finished.")
                return 1
            time.sleep(min(poll_delay(polls, FAN_POLL_SECONDS, QUICK_POLL_FIRST_SECONDS), remaining))
            polls += 1
        if len(dead) < len(job_ids):
            time.sleep(_grace_seconds(ctx, [j for j in job_ids if j not in dead]))
        # Other jobs on this session (an earlier kr run, kr exec ...) must not be killed with it.
        others = [job for job in State.load().jobs if job.session == sid and job.id not in job_ids]
        running = []
        other_states = SessionStates(remote)
        for job in others:
            try:
                if _exit_code(ctx, job.id) is None and not looks_dead(ctx, other_states, job.id, job.started):
                    running.append(job.id)
            except (BotoCoreError, ClientError):
                running.append(job.id)  # can't tell: assume it runs
        if running:
            hint_unavailable()
            _leave_running(sid, f"Another job on this session may still be running ({', '.join(running[-3:])}).")
            return 1 if dead or failed else 0
        if dead:
            hint_unavailable()
            _leave_running(sid, f"{len(dead)} job(s) look dead ({', '.join(job_id[-4:] for job_id in dead)}); "
                           "check them with `kr logs JOB`.")
            return 1
    except KeyboardInterrupt:
        say("")
        hint_unavailable()
        _leave_running(sid, "Stopped waiting.")
        return 130
    say("All jobs finished." if not failed else f"All jobs finished; {len(failed)} failed: {', '.join(failed)}.")
    hint_unavailable()  # kr fan never prompts
    try:
        ended = remote.stop()
    except KeyboardInterrupt:
        _leave_running(sid, "Interrupted while stopping.")
        return 130
    except Exception as error:  # noqa: BLE001 - keep the job results; say how to retry
        _leave_running(sid, f"Couldn't stop the session: {error}.")
        return 1
    say(f"Stopped session ...{sid[-6:]}." if ended else f"Session ...{sid[-6:]} had already ended.")
    ctx.state.forget_session(sid)
    ctx.state.save()
    return 1 if failed else 0


class WorkspaceGone(KrError):
    """The runtime has no workspace for the job: its session ended."""


def job_workdir(remote: Remote, job_id: str) -> str:
    """The job's workspace path on that session's disk, or WorkspaceGone (a KrError) if it's gone."""
    rc, out = remote.run(f"{KR_REMOTE} workdir {job_id}")
    text = out.strip()
    if rc != 0:
        try:
            message = json.loads(text[text.find("{"):]).get("error")
        except ValueError:
            message = None
        raise WorkspaceGone(message or f"Couldn't find job {job_id}'s workspace; its session has probably ended.")
    return text.splitlines()[-1]


def _keep_old_guards(ctx: Context, old_job: str, protect_tests: bool, role: str | None) -> tuple[bool, str | None]:
    """A handoff starts a new job: it keeps protect_tests and the role of the old job's spec.json (read from S3),
    so the handoff is not less guarded than the job it continues. Flags given on the command line still apply."""
    try:
        text = _s3_first(ctx.s3(), ctx.cfg.bucket, job_prefix(ctx.cfg.developer, old_job), ("spec-live", "spec.json"))
        old = json.loads(text) if text else {}
    except Exception as error:  # noqa: BLE001 - S3 or a malformed spec: say so, the flags given still apply
        say(f"Couldn't read job {old_job[-4:]}'s settings ({strip_urls(str(error))}); "
            "pass --protect-tests and --role again if the job used them.")
        return protect_tests, role
    if not isinstance(old, dict):
        return protect_tests, role
    if old.get("protect_tests") is True and not protect_tests:
        protect_tests = True
        say("Keeping --protect-tests from the old job.")
    old_role = old.get("role")
    if not role and isinstance(old_role, str) and old_role in ROLES:
        role = old_role
        say(f"Keeping role {old_role} from the old job.")
    return protect_tests, role


RESUME_PROBE_GRACE_SECONDS = 600  # idle this long past idle_timeout (and nothing unfinished) before the probe is skipped


def _session_surely_gone(ctx: Context, session_id: str) -> bool:
    """True when kr can tell without asking the session that it ended: stopped, past the 8 hour cap, or idle for
    idle_timeout + 10 min with no job of this machine on it that lacks an exit code. Any doubt (an S3 error, a job
    that may still run, no record of the session) returns False so the probe stays."""
    now = time.time()
    if session_ended(ctx.state, session_id, ctx.cfg.idle_timeout, now):
        return True
    record = next((r for r in ctx.state.sessions if r.id == session_id), None)
    if record is None or record.last_used <= 0 or now - record.last_used < ctx.cfg.idle_timeout + RESUME_PROBE_GRACE_SECONDS:
        return False
    on_it = [job.id for job in ctx.state.jobs if job.session == session_id]
    try:
        codes = parallel_map(lambda job_id: _exit_code(ctx, job_id), on_it)
    except Exception:  # noqa: BLE001 - cannot tell: keep the probe
        return False
    return all(isinstance(code, str) and code for code in codes)


def cmd_resume(ctx: Context, job_ref: str | None, prompt: str, model: str | None, background: bool,
               protect_tests: bool = False, role: str | None = None, engine: str | None = None,
               max_usd: float | None = None) -> int:
    if not engine:
        require_prompt(prompt)  # with --engine the prompt is optional (a handoff), checked below
    previous = ctx.state.find_job(job_ref, modes=("run", "resume"))
    handoff = bool(engine) and resolve_engine(engine) != previous.engine
    if not handoff:
        require_prompt(prompt)
    role = normalize_role(role)
    if handoff:
        engine = resolve_engine(engine)  # a handoff: the other engine, a fresh conversation (formats differ)
        require_engine_set_up(ctx.cfg, engine)
        protect_tests, role = _keep_old_guards(ctx, previous.id, protect_tests, role)
    else:
        engine = previous.engine  # the saved default and $KR_ENGINE do not apply: the conversation belongs to its engine
    model = claude_model(model) if engine == "claude" else model
    budget = _max_usd_key(max_usd, engine)
    job_id = new_job_id()
    spec = {"mode": "resume", "prompt": prompt, "resume_job": previous.id, "model": model,
            "repo": {"slug": previous.repo}, "protect_tests": protect_tests, **_engine_key(engine), **budget}
    if handoff:
        spec["engine"] = engine  # kiro too: the runtime must see an engine that differs from the old job's
        record = engine_unavailable(ctx, previous.id)
        spec["handoff_from"] = {"job": previous.id, "engine": previous.engine,
                                "reason": record["reason"] if record else None}
    if role:
        spec["role"] = role
    say(f"Continuing job {previous.id} as {job_id}"
        + (f" on the {engine} engine (a fresh conversation; the work on the branch carries over)" if handoff else ""))
    summary = prompt or f"[handoff from {previous.engine}]"
    gone: WorkspaceGone | None = None
    if _session_surely_gone(ctx, previous.session):
        # Probing would boot an empty microVM (about 25 s) only to learn what kr already knows.
        gone = WorkspaceGone(f"Job {previous.id}'s session has ended.")
    else:
        try:
            with ctx.job_session(previous.session) as remote:
                job_workdir(remote, previous.id)
                _start_recorded(ctx, remote, job_id, "resume", previous.repo, summary, spec, engine)
        except WorkspaceGone as error:
            gone = error  # job_session already stopped the idle lookup session
    if gone is not None:
        # The session that ran the job ended. The runtime rebuilds the workspace from the branch it saved
        # and restores the conversation from shared storage, so the job starts in the current session
        # (or a new one) instead of failing.
        say(f"{gone}\nStarting in a new session: the runtime restores the saved conversation and the work "
            "the job saved to your fork.")
        remote = ctx.work_session(mode="resume", repo=previous.repo)
        _start_recorded(ctx, remote, job_id, "resume", previous.repo, summary, spec, engine)
    return _after_start(ctx, remote, job_id, background, follow_up=True, engine=engine, offer=True)


ENGINE_UNAVAILABLE_NAME = "engine-unavailable-live"  # put to S3 by kr-remote when the engine stopped the job
_STATE_MARKERS = {"kiro-credits": "no credits", "kiro-throttle": "throttled", "kiro-auth": "no auth",
                  "bedrock-throttle": "throttled", "bedrock-quota": "no quota", "bedrock-denied": "no access"}


def other_engine(engine: str) -> str:
    return "kiro" if engine == "claude" else "claude"


def engine_unavailable(ctx: Context, job_id: str) -> dict | None:
    """The {reason, engine, message} kr-remote recorded when the job's engine stopped it, else None. Also None
    when S3 can't be read or the object is malformed: the hint is a courtesy and never changes a job's result."""
    try:
        text = _s3_text(ctx.s3(), ctx.cfg.bucket, job_prefix(ctx.cfg.developer, job_id) + ENGINE_UNAVAILABLE_NAME)
        record = json.loads(text) if text else None
    except Exception:  # noqa: BLE001 - S3 errors, a malformed object: no hint, the job's result stands
        return None
    if isinstance(record, dict) and record.get("reason") in _STATE_MARKERS and record.get("engine") in ("kiro", "claude"):
        return record
    return None


def state_marker(record: dict | None) -> str | None:
    return _STATE_MARKERS.get(record["reason"]) if record else None


def handoff_hint(job_id: str, record: dict) -> str:
    return f"kr resume {job_id[-4:]} --engine {other_engine(record['engine'])}"


def print_handoff_hint(job_id: str, record: dict, cfg: Config | None = None) -> None:
    """One hint line on the progress stream: what stopped the job and the command that continues it on the other engine.
    With cfg, an engine the developer did not set up is not offered; the line says how to add it."""
    message = str(record.get("message") or record["reason"])[:100]
    other = other_engine(record["engine"])
    if cfg is not None and other not in developer_engines(cfg):
        fix = "kr keys" if other == "kiro" else "kr onboard"
        say(f"Job {job_id[-4:]} stopped: {message}. The {other} engine isn't set up for you; `{fix}` adds it.")
        return
    say(f"Job {job_id[-4:]} stopped: {message}. Continue on {other}: {handoff_hint(job_id, record)}")


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _offer_handoff(ctx: Context, job_id: str) -> int | None:
    """After a foreground job ended: when its engine was the cause, print the hint or, on a terminal, ask
    whether to continue on the other engine. Returns the handoff job's exit code when the user said yes."""
    record = engine_unavailable(ctx, job_id)
    if record is None:
        return None
    other = other_engine(record["engine"])
    if other not in developer_engines(ctx.cfg):  # no offer for an engine that would fail at the runtime
        print_handoff_hint(job_id, record, ctx.cfg)
        return None
    if _interactive():
        _print_stop_reason(job_id, record)
        try:
            answer = input(f"Continue on {other}? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() in ("y", "yes"):
            return cmd_resume(ctx, job_id, "", None, False, engine=other)  # keeps protect_tests and role
        say(f"Later: {handoff_hint(job_id, record)}")
        return None
    print_handoff_hint(job_id, record, ctx.cfg)
    return None


def _print_stop_reason(job_id: str, record: dict) -> None:
    say(f"Job {job_id[-4:]} stopped: {str(record.get('message') or record['reason'])[:100]}.")


def _after_start(ctx: Context, remote: Remote, job_id: str, background: bool, follow_up: bool,
                 engine: str = "kiro", offer: bool = False) -> int:
    short = job_id[-4:]
    if background:
        say(f"Running in the background. Watch it with: kr logs {short}")
        say("When you're done with the session: kr stop")
        return 0
    say("Ctrl+C stops watching; the job keeps running.\n")
    try:
        state = follow(remote, job_id)
    except KeyboardInterrupt:
        say(f"\nStopped watching. The job is still running: kr logs {short}")
        return 130
    ctx.state.touch_session(remote.session_id)
    ctx.state.save()
    say("")
    if follow_up and exit_status(state) == 0:
        say(f'Follow up in the same conversation: kr resume {short} "<message>"')
    say("Done with the session? kr stop")
    if exit_status(state) != 0 and state not in ("running", "stopped"):
        handed = _offer_handoff(ctx, job_id) if offer else None
        if handed is not None:
            return handed
        if not offer and (record := engine_unavailable(ctx, job_id)):
            print_handoff_hint(job_id, record, ctx.cfg)
    return exit_status(state)


# ------------------------------------------------------------------ exec


def _exec_repo(ctx: Context, root: Path) -> dict:
    try:
        repo = detect_repo(ctx.cfg.github_user, root)
        slug, upstream = repo.slug, repo.upstream
    except KrError:
        name = re.sub(r"[^A-Za-z0-9_.-]", "-", root.name)
        if not re.search(r"[A-Za-z0-9]", name):  # e.g. the root of a drive: no usable folder name
            name = "repo"
        slug, upstream = "local/" + name, None
    return {"slug": slug, "upstream": upstream, "remotes": github_remote_urls(root)}


def _join_thread(thread: threading.Thread) -> None:
    """Join in short slices: an untimed join cannot be interrupted by Ctrl+C on Windows."""
    while thread.is_alive():
        thread.join(0.2)


def _clean_commit(root: Path, history: bool, find_repo) -> tuple[str | None, dict]:
    """(commit, repo): HEAD's commit id when the work tree is clean and HEAD is already on a remote-tracking
    branch (then no bundle is needed), and the repository description from find_repo().
    `git status`, the pushed check and the diff run in parallel on threads while the remotes are read.

    With uncommitted changes the status is kept for snapshot_bundle, which would otherwise ask git again."""
    if history:  # --history asks for the full history in a bundle
        return None, find_repo()
    outcome: dict = {}

    def read() -> None:
        try:
            outcome["probe"] = gitlocal.probe(root)
        except Exception:  # noqa: BLE001 - snapshot_bundle reads it again and reports the real error
            outcome["probe"] = None

    thread = threading.Thread(target=read)
    thread.start()
    try:
        repo = find_repo()
    finally:
        _join_thread(thread)
    found = outcome.get("probe")
    if found is None:
        return None, repo
    if found.state.clean and found.pushed:
        return found.state.head, repo
    gitlocal.prime_state(root, found.state)
    gitlocal.prime_probe(root, found)
    return None, repo


def _upload_snapshot(ctx: Context, root: Path, key: str, kind: str):
    snap = snapshot_bundle(root, kind=kind)
    try:
        ctx.s3().upload_file(str(snap.path), ctx.cfg.bucket, key)
    finally:
        snap.path.unlink(missing_ok=True)
    described = {"changes": "changes since your remote branches", "history": "full history",
                 "files": "files only, no git history"}[snap.kind]
    say(f"Uploaded {snap.size / 1024:.0f} KB ({described})")
    return snap


class SharedSnapshots:
    """One snapshot of the working tree per kind, built, scanned and uploaded once for many imports (kr shard).

    The key lives under the developer's exchange prefix, so every runtime may import it. Thread safe."""

    def __init__(self, ctx: Context, root: Path, name: str):
        self.ctx, self.root, self.name = ctx, root, name
        self._lock = threading.Lock()
        self._done: dict[str, tuple[str, str, str]] = {}  # requested kind -> (key, ref, actual kind)

    def get(self, kind: str) -> tuple[str, str, str]:
        with self._lock:
            if kind not in self._done:  # a failure is not cached: the next caller tries again
                key = f"exchange/{self.ctx.cfg.developer}/{self.name}/changes-{kind}.bundle"
                snap = _upload_snapshot(self.ctx, self.root, key, kind)
                self._done[kind] = (key, snap.ref, snap.kind)
            return self._done[kind]


class _BackgroundWake:
    """remote.wake() on a thread, started at once; join() waits for it and raises its error the way run would."""

    def __init__(self, remote: Remote):
        self.remote = remote
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._wake, daemon=True)
        self.thread.start()

    def _wake(self) -> None:
        try:
            self.remote.wake()
        except BaseException as error:  # noqa: BLE001 - re-raised by join, in the caller's thread
            self.error = error

    def join(self) -> None:
        _join_thread(self.thread)
        error, self.error = self.error, None
        if error is None:
            return
        if isinstance(error, KrError) or not _transient(error):
            raise error
        if _unreachable(error):  # offline: the plain hint, without the long endpoint URL
            raise KrError(NETWORK_HINT.format(error=type(error).__name__)) from error
        raise KrError(f"The connection to the runtime failed ({type(error).__name__}: {error}).") from error


def _stop_woken(ctx: Context, remote: Remote, waker: _BackgroundWake) -> None:
    """Stop a session that was woken for a job that will not start, unless a job of yours runs on it. Never raises."""
    _join_thread(waker.thread)
    if not remote._woken:
        return
    try:
        from .pool import is_busy

        if is_busy(ctx, remote.session_id):
            return
        remote.stop()
    except Exception as error:  # noqa: BLE001 - the original failure matters more
        say(f"Couldn't end session ...{remote.session_id[-6:]}: {error}\n"
            f"It ends after the idle timeout, or run: kr stop --session {remote.session_id}")


_ONESHELL: contextvars.ContextVar[_OneShell | None] = contextvars.ContextVar("kr_oneshell", default=None)
_NO_EXEC_RUN: set[str] = set()  # sessions whose runtime image has no `exec-run` yet (older image)
_NO_PATCH_SPEC: set[str] = set()  # sessions whose runtime image can't import a pushed commit plus a patch
_NO_COMMIT_SPEC: set[str] = set()  # sessions whose runtime image can't import a commit id without a bundle


class _OneShell:
    """`kr-remote exec-run`: import, start and the first part of the log in one shell.

    The runtime prints the import-bundle JSON line, then (if the import worked) the start JSON line, then
    the framed log. This reads that stream line by line. `record` runs once the import worked, before the job
    can start on the runtime, so a dropped connection never leaves an unrecorded job.
    """

    def __init__(self, ctx: Context, remote: Remote, job_id: str, mode: str, repo: str, summary: str,
                 spec: dict, background: bool):
        self.ctx, self.remote, self.job_id = ctx, remote, job_id
        self.record_args = (mode, repo, summary)
        self.spec, self.background = spec, background
        self.reader = FramedReader()
        self.imported: dict | None = None
        self.start: dict | None = None
        self.recorded = False
        self.announced = False
        self.interrupted = False
        self.noise = ""
        self._buffer = ""

    def reset(self) -> None:
        self.imported, self.noise, self._buffer = None, "", ""

    def feed(self, text: str) -> None:
        self._buffer += text
        while (newline := self._buffer.find("\n")) >= 0:
            line, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
            self._line(line.rstrip("\r") + "\n")

    def _line(self, line: str) -> None:
        if self.start is None and line.startswith("{"):
            data = parse_json_output(line)
            if isinstance(data, dict):
                if self.imported is None:
                    self.imported = data
                    if data.get("ok"):
                        self.ctx.record(self.job_id, self.remote.session_id, *self.record_args)
                        self.recorded = True
                else:
                    self.start = data
                    if data.get("ok"):
                        say(f"Job {self.job_id}: {self.record_args[2]}")
                        self.announced = True
                return
        if self.start is not None and self.start.get("ok"):
            self.reader.feed(line)
        elif len(self.noise) < 2000:
            self.noise += line

    def command(self) -> str:
        return f"{KR_REMOTE} exec-run {self.job_id}"

    def stdin(self, repo: dict, bundle: dict) -> bytes:
        return json.dumps({"repo": repo, "bundle": bundle, "job": self.spec, "follow": not self.background}).encode()

    def unsupported(self, out: str) -> bool:
        """True when the runtime answered with an argparse error: it has no exec-run."""
        text = self.noise + out
        return self.imported is None and ("invalid choice" in text or "unrecognized arguments" in text)


def _import_changes(ctx: Context, remote: Remote, root: Path, job_id: str, repo: dict, history: bool,
                    shared: SharedSnapshots | None = None, ready=None, commit: str | None = None,
                    patch: bool = False) -> None:
    """Get the working tree onto the runtime, falling back to bigger, self-contained bundles.

    0. With `commit` (a clean tree whose HEAD is already on GitHub): just the commit id, no bundle at all.
       A runtime that can't use it (older image, commit not fetchable) answers not-ok and step 1 follows.
    0b. With `patch` (a dirty tree whose HEAD is already on GitHub): that commit id plus a small tar of your
       changes (`git diff --binary` and the untracked files), built without any git process. The runtime applies
       it. An older image or a patch that doesn't apply: step 1 follows.
    1. Just your changes; the runtime fetches the rest from GitHub (fails for repos it can't read).
    2. Full history (fails for shallow clones).
    3. The files alone, as one commit without history (always works).

    When cmd_exec has set `_ONESHELL`, each attempt is one `exec-run` shell that also starts the job and streams its log; a
    runtime without exec-run is detected and the three-shell path is used instead (check `oneshell.start`).
    """
    oneshell = _ONESHELL.get()
    key = f"exchange/{ctx.cfg.developer}/{job_id}/changes.bundle"
    order = ["history", "files"] if history else ["changes", "history", "files"]
    tried: set[str] = set()
    result: dict = {}
    attempts: list[str | None] = [None] if commit is not None and remote.session_id not in _NO_COMMIT_SPEC else []
    if patch and shared is None and remote.session_id not in _NO_PATCH_SPEC:
        attempts.append("patch")
    attempts += order
    for kind in attempts:
        if kind is None:  # the commit id alone
            snap_kind = "commit"
            bundle = {"commit": commit}
        elif kind == "patch":
            snap = gitlocal.snapshot_patch(root)
            if snap is None:  # something only the bundle path handles
                continue
            patch_key = key.replace("changes.bundle", "changes.patch")
            try:
                ctx.s3().upload_file(str(snap.path), ctx.cfg.bucket, patch_key)
            finally:
                snap.path.unlink(missing_ok=True)
            say(f"Uploaded {snap.size / 1024:.0f} KB (your changes on top of a commit that is on GitHub)")
            snap_kind = "patch"
            bundle = {"key": patch_key, "ref": "refs/kr/patch", "patch_base": snap.commit}
        else:
            if kind in tried:  # snapshot_bundle may already have upgraded to a later kind
                continue
            if shared is not None:
                use_key, ref, snap_kind = shared.get(kind)
            else:
                snap = _upload_snapshot(ctx, root, key, kind)
                use_key, ref, snap_kind = key, snap.ref, snap.kind
            tried.add(snap_kind)
            bundle = {"key": use_key, "ref": ref}
        spec = json.dumps({"repo": repo, "bundle": bundle}).encode()
        if ready is not None:
            ready()  # the wake started in the background must be over before the first command
            ready = None
        # Not run_json: it raises on ok:false, and the reason is what picks the next bundle.
        if oneshell is not None and remote.session_id not in _NO_EXEC_RUN:
            result = _exec_run_attempt(ctx, remote, oneshell, repo, bundle)
            if result is None:  # an older image: this and every later attempt use import-bundle
                _NO_EXEC_RUN.add(remote.session_id)
                oneshell.reset()
        else:
            result = None
        if result is None:
            rc, out = remote.run(f"{KR_REMOTE} import-bundle {job_id}", stdin=spec)
            result = parse_json_output(out.strip())
            if not isinstance(result, dict):
                raise KrError(f"Unexpected output from the runtime (exit {rc}):\n{out.strip()[-2000:]}")
        if result.get("ok"):
            return
        if snap_kind == "commit":  # an older image rejects the spec; otherwise the commit isn't on GitHub
            if "bundle ref must be" in str(result.get("error", "")):
                _NO_COMMIT_SPEC.add(remote.session_id)
            continue  # send the bundle instead
        if snap_kind == "patch":  # an older image can't read it (invalid-bundle); otherwise it didn't apply
            if result.get("reason") == "invalid-bundle":
                _NO_PATCH_SPEC.add(remote.session_id)
            continue  # send the bundle instead
        if snap_kind == "files" or result.get("reason") not in ("missing-prerequisites", "invalid-bundle"):
            break  # a bigger bundle can't help (and costs another upload)
        reason = ("couldn't fetch the commits your changes build on"
                  if result.get("reason") == "missing-prerequisites" else "couldn't use that bundle")
        say(f"The runtime {reason}; trying a self-contained one.")
    raise KrError(f"The runtime couldn't import your changes: {result.get('detail') or result.get('error') or result.get('reason')}")


def _exec_run_attempt(ctx: Context, remote: Remote, shell: _OneShell, repo: dict, bundle: dict) -> dict | None:
    """One `exec-run` shell. Returns the import result (not ok: the caller tries the next bundle), or None
    when the runtime has no exec-run. On an ok result the job is started (or recovered) and shell.reader
    holds the log so far; shell.interrupted says the user pressed Ctrl-C while watching."""
    shell.reset()
    try:
        rc, out = remote.run(shell.command(), stdin=shell.stdin(repo, bundle), on_text=shell.feed)
    except KeyboardInterrupt:
        if not shell.recorded or not (shell.start or {}).get("ok"):
            raise
        shell.interrupted = True
        return {"ok": True}
    except Exception as error:
        if shell.imported is None or not shell.imported.get("ok"):
            raise
        if shell.start is None or not shell.start.get("ok"):  # no answer, or a refusal: did it go through?
            _recover_start(ctx, remote, shell.job_id,
                           error if shell.start is None else KrError(shell.start.get("error") or str(error)))
        return {"ok": True}  # started; the log is picked up again by follow()
    if shell.unsupported(out):
        return None
    if shell.imported is None:
        raise KrError(f"Unexpected output from the runtime (exit {rc}):\n{(shell.noise or out).strip()[-2000:]}")
    if not shell.imported.get("ok"):
        return shell.imported
    if shell.start is None or not shell.start.get("ok"):
        message = (shell.start or {}).get("error") or f"The runtime command failed (exit {rc})."
        _recover_start(ctx, remote, shell.job_id, KrError(message))
    return {"ok": True}


def _subdir(root: Path) -> str | None:
    """Where you are inside the repository, so the command runs there like it would locally."""
    try:
        relative = Path.cwd().resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return relative.as_posix() if relative.parts else None


def cmd_exec(ctx: Context, command: str, background: bool, history: bool, fetch_paths: list[str],
             new_session: bool) -> int:
    if not command.strip():
        raise KrError("The command is empty.")
    root = repo_root()
    was_fresh = ctx.state.session_is_fresh(ctx.cfg.idle_timeout) and not new_session
    current = ctx.state.session
    started: dict = {}

    def start_session(found: dict) -> None:
        # A session that probably ended boots a microVM: start that while the git probe still runs (it is joined when
        # this returns) and while the snapshot is built and uploaded. Only the wake moves earlier: the snapshot step
        # still waits for the probe and the secret scan.
        remote = ctx.work_session(new_session, "exec", found["slug"], hold=True)
        started["remote"] = remote
        started["waker"] = None if was_fresh and remote.session_id == current else _BackgroundWake(remote)

    def find_and_start() -> dict:
        found = _exec_repo(ctx, root)
        start_session(found)
        return found

    commit, repo = _clean_commit(root, history, find_and_start)
    if "remote" not in started:  # a find_repo that was never called
        start_session(repo)
    remote, waker = started["remote"], started["waker"]
    try:
        job_id = new_job_id()
        spec = {"mode": "exec", "command": command, "repo": repo, "subdir": _subdir(root)}
        if waker is None and remote.session_id not in _NO_EXEC_RUN:
            getattr(remote, "preopen", lambda: None)()  # the ~1 s shell open overlaps building and uploading the snapshot
        shell = _OneShell(ctx, remote, job_id, "exec", repo["slug"], command, spec, background)
        try:
            extra = (None, waker.join) if waker else ()  # (shared, ready)
            more = {"commit": commit} if commit else {}
            if not commit and not history and gitlocal.patch_base(root):
                more["patch"] = True
            oneshell_var = _ONESHELL.set(shell)
            try:
                with gitlocal.deferred_cleanup():  # the snapshot's temporary ref goes while the bundle uploads
                    _import_changes(ctx, remote, root, job_id, repo, history, *extra, **more)
            finally:
                _ONESHELL.reset(oneshell_var)
        except BaseException:
            if waker is not None and not shell.recorded:
                _stop_woken(ctx, remote, waker)  # a session woken for nothing would idle and bill
            raise
        if not shell.recorded:  # a runtime without exec-run: import-bundle ran, now start and follow
            _start_recorded(ctx, remote, job_id, "exec", repo["slug"], command, spec)
    finally:
        getattr(remote, "close_preopen", lambda: None)()
        _release_hold(remote.session_id)
    if not shell.announced:
        say(f"Job {job_id}: {command}")
    if background:
        say(f"Running in the background. Watch it with: kr logs {job_id[-4:]}")
        if fetch_paths:
            say(f"Download files when it's done: kr fetch {' '.join(shlex.quote(p) for p in fetch_paths)} "
                f"--job {job_id[-4:]}")
        return 0
    if shell.interrupted and shell.reader.exit is None:
        say(f"\nStopped watching. The command is still running: kr logs {job_id[-4:]}")
        return 130
    try:
        state = follow(remote, job_id, reader=shell.reader) if shell.recorded else follow(remote, job_id)
    except KeyboardInterrupt:
        say(f"\nStopped watching. The command is still running: kr logs {job_id[-4:]}")
        return 130
    ctx.state.touch_session(remote.session_id)
    ctx.state.save()
    code = exit_status(state)
    if fetch_paths:
        try:
            _fetch(ctx, remote, job_id, fetch_paths, Path.cwd())
        except KrError as error:
            say(f"Couldn't download {' '.join(fetch_paths)}: {error}")
            code = code or 3
    return code


# ------------------------------------------------------------------ logs / status / fetch


def _s3_get(s3, bucket: str, key: str) -> tuple[str | None, float | None]:
    """An object's text and its last-modified time (epoch seconds), or (None, None) when it doesn't exist.
    Any other error (AccessDenied, network) is raised."""
    try:
        response = s3.get_object(Bucket=bucket, Key=key)
        text = response["Body"].read().decode("utf-8", errors="replace")
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return None, None
        raise
    modified = response.get("LastModified")
    return text, modified.timestamp() if hasattr(modified, "timestamp") else None


def _s3_text(s3, bucket: str, key: str) -> str | None:
    """An object's text, or None when it doesn't exist. Any other error (AccessDenied, network) is raised."""
    return _s3_get(s3, bucket, key)[0]


def _s3_first(s3, bucket: str, prefix: str, names: tuple[str, ...]) -> str | None:
    """The first of the job's objects that exists. kr-remote puts the `*-live` copies at once, the mounted
    files arrive about a minute later (or never on an old image), so the live name comes first."""
    for name in names:
        text = _s3_text(s3, bucket, prefix + name)
        if text:
            return text
    return None


def _s3_exists(s3, bucket: str, key: str) -> bool:
    """True when the object exists (a head request, no body). Any error but "missing" is raised."""
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return False
        raise
    return True


def _final_log(s3, bucket: str, prefix: str) -> tuple[str, int | None] | None:
    """(text, full size in bytes from the log-size metadata or None) of output-final.log, or None when missing."""
    try:
        response = s3.get_object(Bucket=bucket, Key=prefix + "output-final.log")
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return None
        raise
    data = response["Body"].read()
    try:
        size = int((response.get("Metadata") or {}).get("log-size", ""))
    except (TypeError, ValueError):
        size = None
    return data.decode("utf-8", errors="replace"), (size if size is not None and size > len(data) else None)


LOG_SETTLE_WINDOW = 60  # seconds after the exit code within which the synced log may still be growing
LOG_SETTLE_SECONDS = 0.5
LOG_SETTLE_ROUNDS = 18  # 18 x 0.5 s: the same 9 s worst case as 3 x 3 s, but it stops as soon as two reads agree


def _s3_failed(ctx: Context, error: BaseException, what: str) -> None:
    """An S3 read failed and the session is the fallback. Raises (so the hint is said once, by the caller of
    main) when the session path would fail the same way: an expired login or no connection to AWS."""
    hint = login_hint(error, ctx.cfg.profile)
    if hint and not isinstance(error, ReadTimeoutError):
        raise KrError(strip_urls(hint)) from error
    say(f"Couldn't read {what} from S3 ({strip_urls(str(error))}); asking the session instead.")


def _read_job_end(s3, bucket: str, prefix: str):
    """(exit code, its modified time, output-final.log, output.log) read in parallel. The output.log read is
    only needed when output-final.log is missing, so its errors are dropped when the final log exists."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=3) as pool:
        code_f = pool.submit(read_exit_code, lambda key: _s3_get(s3, bucket, key), prefix)
        final_f = pool.submit(_final_log, s3, bucket, prefix)
        log_f = pool.submit(_s3_text, s3, bucket, prefix + "output.log")
        code, finished = code_f.result()
        if not code:
            return code, finished, None, None
        final = final_f.result()
        try:
            log = log_f.result()
        except (BotoCoreError, ClientError):
            if final is None:
                raise
            log = None
    return code, finished, final, log


def _logs_from_s3(ctx: Context, job_id: str) -> int | None:
    """Print a finished job's log straight from S3. None means: use the session path instead.

    The log is synced separately from `exit_code`, so right after the job ended the copy can still be
    missing its last lines. In that case wait until two reads agree.
    """
    bucket, prefix = ctx.cfg.bucket, job_prefix(ctx.cfg.developer, job_id)
    settled = True
    try:
        s3 = ctx.s3()
        code, finished, final, log = _read_job_end(s3, bucket, prefix)
        if not code:
            return None  # no exit code yet: the job is running (or its copy isn't synced); follow it live
        if final is not None:
            log = final[0]
        if final is None and log is not None and finished is not None and time.time() - finished < LOG_SETTLE_WINDOW:
            for _ in range(LOG_SETTLE_ROUNDS):
                time.sleep(LOG_SETTLE_SECONDS)
                again = _s3_text(s3, bucket, prefix + "output.log")
                settled = again == log
                log = again if again is not None else log
                if settled:
                    break
    except (BotoCoreError, ClientError) as error:
        _s3_failed(ctx, error, "the log")
        return None
    if log is None:
        say("The log isn't in S3 yet; asking the session instead.")
        return None
    sys.stdout.write(log)
    sys.stdout.flush()
    if final and final[1]:
        say(f"\nThe log is capped: only the last {len(log.encode()) // 1024} KB of {final[1] // 1024} KB are shown.")
    if not settled:
        say(f"\nThe job just ended and its log was still being copied to S3, so the end may be missing. "
            f"Run kr logs {job_id[-4:]} again in a minute.")
    with contextlib.suppress(Exception):  # these lines are a courtesy: they never change the log or the exit code
        result = read_job_result(s3, bucket, prefix)
        cost = cost_text(result)
        if cost != "-":
            say(f"\nCost: {cost} (estimate from tokens; your AWS bill is the final word)")
        if result and result.get("protected"):
            say(protected_line(result["protected"]))
    return exit_status(code.strip())


def cmd_logs(ctx: Context, job_ref: str | None, keep_following: bool) -> int:
    job = ctx.state.find_job(job_ref)
    from_s3 = _logs_from_s3(ctx, job.id)
    if from_s3 is not None:
        return from_s3
    if session_ended(ctx.state, job.session, ctx.cfg.idle_timeout, time.time()):
        # Never wake an ended session just to look: it would start a new, empty microVM.
        log = None
        with contextlib.suppress(BotoCoreError, ClientError):
            log = _s3_text(ctx.s3(), ctx.cfg.bucket, job_prefix(ctx.cfg.developer, job.id) + "output.log")
        if log:
            sys.stdout.write(log)
            sys.stdout.flush()
        say("\nThis job stopped before it finished: its session ended (maximum lifetime or `kr stop`). "
            "kr did not start a session to look." + ("" if log else " No log was saved in S3."))
        return STOPPED_EXIT
    with ctx.tool_session(job.session) as remote:
        try:
            state = follow(remote, job.id, keep_following=keep_following)
        except KeyboardInterrupt:
            say("\nStopped watching.")
            return 130
    if state == "running":
        say(f"\nStill running. Follow it with: kr logs {job.id[-4:]}")
    elif state == "stopped":
        say("\nThis job stopped before it finished: its session ended (maximum lifetime or `kr stop`).")
    return exit_status(state) if state not in ("running",) else 0


def _utc_seconds(timestamp: str) -> int:
    """Epoch seconds of a kr-remote UTC timestamp (2026-01-02T03:04:05Z), or 0 when it doesn't parse."""
    try:
        return calendar.timegm(time.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return 0


def _started_from_id(prefix: str) -> str:
    """The start time (kr-remote's 2026-01-02T03:04:05Z form, UTC) in a job id jYYYYMMDD-HHMMSS-xxxxxx, or ""."""
    job_id = prefix.rstrip("/").rsplit("/", 1)[-1]
    match = re.fullmatch(r"j(\d{8}-\d{6})-[0-9a-f]{6}", job_id)
    if not match:
        return ""
    try:
        parsed = time.strptime(match.group(1), "%Y%m%d-%H%M%S")
    except ValueError:
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", parsed)


def _age(timestamp: str) -> str:
    started = _utc_seconds(timestamp)  # the timestamp is UTC
    if not started:
        return "?"
    minutes = max(0, int((time.time() - started) // 60))
    return f"{minutes}m" if minutes < 120 else f"{minutes // 60}h" if minutes < 2880 else f"{minutes // 1440}d"


_RESULT_NUMBER_KEYS = ("exit_code", "blocked", "engine_retries", "protected")


def _plain_text(value, limit: int) -> str:
    """Untrusted text (a prompt, a repo name, a guard message) without terminal escapes or control characters."""
    from .wait import _ANSI, _CONTROL

    return " ".join(_CONTROL.sub("", _ANSI.sub("", str(value))).split())[:limit]


def _number(value, integer: bool = False):
    """The finite non-negative number, else None (bool is not a number here)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return int(value) if integer else value


def _clean_result(raw) -> dict | None:
    """The few result.json fields `ns status` shows, each checked: exit_code, duration_s, cost_usd, cost_source,
    reason, blocked, guard_msg, engine_retries, status, branch, max_usd, protected (the count of protected paths
    the job changed; only when above 0). None when raw is not a dict."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for key in _RESULT_NUMBER_KEYS:
        value = _number(raw.get(key), True)
        if value is not None:
            out[key] = value
    for key in ("duration_s", "cost_usd", "max_usd"):
        value = _number(raw.get(key))
        if value is not None:
            out[key] = value
    if "cost_usd" in out:
        out["cost_source"] = raw.get("cost_source") if raw.get("cost_source") == "reported" else "unknown"
    for key, limit in (("reason", 80), ("guard_msg", 80), ("status", 20), ("branch", 80)):
        if isinstance(raw.get(key), str) and raw[key]:
            out[key] = _plain_text(raw[key], limit)
    return out


def read_job_result(s3, bucket: str, prefix: str) -> dict | None:
    """The finished job's result.json (`result-live` first, as `ns office` and `ns merge` read it), reduced to
    what status shows (see _clean_result). None when there is no usable file."""
    try:
        data = json.loads(_s3_first(s3, bucket, prefix, ("result-live", "result.json")) or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    began, ended = _number(data.get("began_at")), _number(data.get("ended_at"))
    duration = ended - began if began is not None and ended is not None and ended >= began else None
    if duration is None and _number(usage.get("duration_ms")) is not None:
        duration = usage["duration_ms"] / 1000
    counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    guard = counts.get("guard") if isinstance(counts.get("guard"), list) else []
    first = guard[0] if guard and isinstance(guard[0], dict) else {}
    audit = data.get("protected") if isinstance(data.get("protected"), dict) else {}
    changed = _number(audit.get("total"), True)
    return _clean_result({
        "protected": changed if changed and changed > 0 else None, "exit_code": data.get("exit_code"),
        "duration_s": duration, "cost_usd": usage.get("cost_usd"),
        "cost_source": usage.get("cost_source"), "reason": data.get("reason"), "blocked": counts.get("blocked"),
        "guard_msg": first.get("msg"), "engine_retries": data.get("engine_retries"),
        "status": data.get("status"), "branch": data.get("branch")})


def protected_line(count: int) -> str:
    """The one line `ns logs` prints when the end-of-job audit found protected paths changed (detect only)."""
    return (f"Protected paths changed: {count} (found after the job ran, not blocked; "
            "the list is under `protected` in the job's result.json)")


def cost_text(result: dict | None) -> str:
    """`~$0.42` for a priced job, `-` when the cost is unknown (still running, Kiro, no result line)."""
    if result and result.get("cost_source") == "reported" and result.get("cost_usd") is not None:
        return f"~${result['cost_usd']:.2f}"
    return "-"


def duration_text(seconds: float | None) -> str:
    """`9s`, `4m12s` or `1h02m`; `-` when unknown."""
    if seconds is None or seconds < 0:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


_ENGINE_STOP_TEXT = {"kiro-credits": "Kiro credits used up", "kiro-throttle": "Kiro throttled the job",
                     "kiro-auth": "Kiro sign-in failed", "bedrock-throttle": "throttled by Bedrock",
                     "bedrock-quota": "Bedrock quota used up", "bedrock-denied": "Bedrock access denied"}


def failure_info(job: dict) -> tuple[str, str] | None:
    """(code, one line) saying why a job failed, or None for a job that did not fail (running, exit 0, unknown).
    The first rule that fits wins: engine stopped it, spend cap, timeout (124), session ended (125 or no exit
    code), commits not pushed (5), setup guard (6), cancelled (>=128), guard blocks, work not saved, a failed
    exec command, else the exit code."""
    state = str(job.get("state") or "")
    result = job.get("result") or {}
    if state == "stopped":
        code = None
    elif state.startswith("finished:") and state != "finished:0":
        try:
            code = int(state.split(":", 1)[1])
        except ValueError:
            return "exit", f"exit {_plain_text(state.split(':', 1)[1], 12)}"
    else:
        return None
    retries = result.get("engine_retries") or 0
    stopped = job.get("engine_unavailable")
    if isinstance(stopped, dict) and stopped.get("reason") in _STATE_MARKERS:
        text = _ENGINE_STOP_TEXT.get(stopped["reason"], "the engine stopped the job")
        if retries and "throttle" in stopped["reason"]:
            text += f" after {retries} {'retry' if retries == 1 else 'retries'}"
        return "engine_unavailable", text
    if result.get("reason") == "budget-exceeded":
        cap = result.get("max_usd")
        return "budget", f"hit the ${cap:g} spend cap (--max-usd)" if cap else "hit the spend cap (--max-usd)"
    if code == 124:
        return "timeout", "timed out (job time limit)"
    if code is None or code == 125:
        return "session_ended", "session ended before the job finished"
    branch = result.get("branch")
    if code == 5:
        return "unpushed", "commits not pushed" + (f"; saved to {branch}" if branch else "")
    if code == 6:
        return "setup_guard", "setup guard stopped the job"
    if code >= 128:
        return "cancelled", "cancelled"
    if result.get("blocked"):
        msg = result.get("guard_msg")
        return "guard_blocked", (f"guard blocked {result['blocked']} command(s)" + (f": {msg[:40]}" if msg else ""))
    if result.get("status") == "failed":
        return "work_not_saved", "work not saved" + (f": {result['reason']}" if result.get("reason") else "")
    if job.get("mode") == "exec":
        return "command_failed", f"command exited {code}"
    return "exit", f"exit {code}"


def failure_reason(job: dict) -> str | None:
    """One line saying why the job failed (see failure_info), or None."""
    info = failure_info(job)
    return info[1] if info else None


def _job_run_seconds(job: dict, now: float) -> float | None:
    """How long a job ran (finished: from result.json), or has run so far (running: since its start)."""
    result = job.get("result") or {}
    if result.get("duration_s") is not None:
        return result["duration_s"]
    if job.get("state") == "running":
        started = _utc_seconds(job.get("started_at") or "")
        return now - started if started else None
    return None


def _job_exit_code(job: dict) -> int | None:
    state = str(job.get("state") or "")
    if state.startswith("finished:"):
        with contextlib.suppress(ValueError):
            return int(state.split(":", 1)[1])
    return (job.get("result") or {}).get("exit_code")


def _day_total(jobs: list[dict]) -> str | None:
    """`Today: $0.44 across 2 jobs; 1 not priced` over the listed jobs started on the local date, else None."""
    today = time.strftime("%Y-%m-%d")
    total, priced, unpriced = 0.0, 0, 0
    for job in jobs:
        started = _utc_seconds(job.get("started_at") or "")
        if not started or time.strftime("%Y-%m-%d", time.localtime(started)) != today:
            continue
        result = job.get("result") or {}
        if result.get("cost_source") == "reported" and result.get("cost_usd") is not None:
            total += result["cost_usd"]
            priced += 1
        else:
            unpriced += 1
    if not priced and not unpriced:
        return None
    return (f"Today: ${total:.2f} across {priced} job{'' if priced == 1 else 's'}; {unpriced} not priced "
            "(estimate from tokens; Kiro and running jobs have no figure)")


def _job_from_s3(s3, bucket: str, prefix: str, now: float) -> dict | None:
    """One job row (same fields as `kr-remote status`) from its synced folder, or None when the folder has
    no readable spec.json (`kr-remote status` skips those too)."""
    def get(name: str) -> str | None:
        return _s3_text(s3, bucket, prefix + name)

    try:
        spec = json.loads(_s3_first(s3, bucket, prefix, ("spec-live", "spec.json")) or "")
    except ValueError:
        return None
    if not isinstance(spec, dict):
        return None
    repo = spec.get("repo")
    summary = next((v for v in (spec.get("command"), spec.get("prompt")) if isinstance(v, str) and v), "")
    mode = spec.get("mode")
    engine = spec.get("engine") if spec.get("engine") in ("kiro", "claude") else None
    code = read_exit_code(lambda name: (get(name), None), "")[0]
    if code:
        state = f"finished:{code}"
    else:
        beat = read_beat(lambda key: _s3_text(s3, bucket, key), prefix)
        if beat is None:
            text, modified = _s3_get(s3, bucket, prefix + "heartbeat")
            beat = int(modified) if text and modified else 0  # like kr-remote: fall back to the file's mtime
        # With no exit code and an old heartbeat the job either stopped or the S3 copy is behind.
        # S3 alone cannot tell which, so say so instead of guessing "stopped".
        state = "running" if now - beat < HEARTBEAT_STALE_SECONDS else "stale"
        if state == "stale":
            # Unless the last sign of life is older than any session can live: then nothing can still run it.
            # (Jobs from images before heartbeat-live, or from sessions kr never recorded, stayed "stale".)
            last = beat or _utc_seconds((get("started_at") or "").strip())
            if last and now - last > SESSION_MAX_SECONDS + HEARTBEAT_STALE_SECONDS:
                state = "stopped"
    ends_at = _time_limit_end(get("time-limit-live")) if state == "running" else None
    result = None
    if state.startswith("finished:"):
        try:
            result = read_job_result(s3, bucket, prefix)
        except (BotoCoreError, ClientError):
            result = None  # cost and reason are a courtesy: the row stays without them
        if result is not None and isinstance(spec.get("max_usd"), (int, float)):
            result = _clean_result({**result, "max_usd": spec["max_usd"]})
    slug = repo.get("slug") if isinstance(repo, dict) else None
    return {"id": prefix.rstrip("/").rsplit("/", 1)[-1], **({"ends_at": ends_at} if ends_at else {}), "mode": mode if isinstance(mode, str) else None, "engine": engine,
            "repo": slug if isinstance(slug, str) else None,
            "summary": summary[:120],
            **({"result": result} if result else {}),
            "started_at": _started_from_id(prefix) or (get("started_at") or "").strip(), "state": state}


TIME_LIMIT_NOTE_SECONDS = 30 * 60  # kr status notes a running job this close to its time limit


def _time_limit_end(text: str | None) -> int | None:
    """ends_at of a time-limit-live object (unix time), None when missing or malformed."""
    try:
        value = json.loads(text or "").get("ends_at")
    except (ValueError, AttributeError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def time_limit_note(job: dict, now: float) -> str | None:
    """A short note for a running job within 30 minutes of its time limit, else None."""
    ends_at = job.get("ends_at")
    if job.get("state") != "running" or not isinstance(ends_at, int):
        return None
    left = ends_at - now
    if left > TIME_LIMIT_NOTE_SECONDS:
        return None
    if left <= 0:
        return f"job {job['id'][-4:]}: past its time limit; it is being stopped and its work saved"
    return (f"job {job['id'][-4:]}: time limit in {max(1, int(left // 60))}m; it is then stopped and its work "
            "saved to a safety branch. Commit and push before then")


def _jobs_from_s3(ctx: Context, limit: int = 20) -> list[dict] | None:
    """The newest jobs, read from the S3 copy of the job folders. None means: use the session path."""
    bucket, base = ctx.cfg.bucket, job_prefix(ctx.cfg.developer)
    try:
        s3 = ctx.s3()
        prefixes: list[str] = []
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=base, Delimiter="/"):
            prefixes += [entry["Prefix"] for entry in page.get("CommonPrefixes", [])]
        if not prefixes:
            say("No job folders found in S3; asking the session instead.")
            return None
        newest = sorted(prefixes, reverse=True)  # job IDs start with a UTC timestamp
        now = time.time()
        jobs = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            # Folders without a readable spec are skipped (as `kr-remote status` does): read on until full.
            for start in range(0, len(newest), limit):
                rows = pool.map(lambda prefix: _job_from_s3(s3, bucket, prefix, now), newest[start:start + limit])
                jobs += [row for row in rows if row]
                if len(jobs) >= limit:
                    break
        jobs = jobs[:limit]
    except (BotoCoreError, ClientError) as error:
        _s3_failed(ctx, error, "job state")
        return None
    return sorted(jobs, key=lambda job: job["started_at"], reverse=True)


def _local_repo_slugs() -> list[str]:
    """Lower-case owner/repo of the GitHub remotes of the repository kr office was started in (none outside one).
    The page treats links to other repositories as unverified: job folders can be written by the job itself."""
    from . import gitlocal
    try:
        found = (gitlocal.parse_github(url) for url in gitlocal.github_remote_urls(gitlocal.repo_root()))
        return sorted({f"{owner}/{name}".lower() for owner, name in filter(None, found)})
    except Exception:  # noqa: BLE001 - not in a repository, or no git: the page then only shows the target
        return []


def cmd_office(ctx: Context, port: int = 0, open_browser: bool = True, limit: int = 30) -> int:
    """Serve the read-only local office view of the developer's jobs (from S3; no session is started)."""
    from .office import run_office
    from .sessions import session_rows

    trusted = _local_repo_slugs()

    def sessions() -> dict:
        """The sessions kr recorded on this machine, read from state.json on every request (AWS is not asked)."""
        state = State.load()
        rows = [] if state._unreadable else session_rows(state.sessions, state.session, ctx.cfg.idle_timeout,
                                                          time.time())
        info = {"sessions": rows, "idle_timeout": ctx.cfg.idle_timeout}
        if trusted:
            info["trusted_repos"] = trusted
        return info

    return run_office(ctx.s3(), ctx.cfg.bucket, ctx.cfg.developer, port, open_browser, limit,
                      profile=ctx.cfg.profile, sessions=sessions)


def _clean_rows(rows) -> list[dict]:
    """Keep only well-formed job rows (a dict with string id, state and started_at); fill the optional fields."""
    if not isinstance(rows, list):
        return []
    clean = []
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("id", "state")):
            continue
        started = row.get("started_at")
        result = _clean_result(row.get("result"))
        clean.append({"id": _plain_text(row["id"], 80), "state": row["state"],
                      "started_at": started if isinstance(started, str) else "",
                      **({"result": result} if result else {}),
                      **({"engine": row["engine"]} if row.get("engine") in ("kiro", "claude") else {}),
                      "mode": row["mode"] if isinstance(row.get("mode"), str) else None,
                      **({"ends_at": row["ends_at"]} if isinstance(row.get("ends_at"), int) else {}),
                      "repo": _plain_text(row["repo"], 120) if isinstance(row.get("repo"), str) else None,
                      "summary": _plain_text(row["summary"], 120) if isinstance(row.get("summary"), str) else ""})
    return clean


def _mark_engine_unavailable(ctx: Context, jobs: list[dict]) -> None:
    """Set job["engine_unavailable"] on the failed jobs whose engine stopped them (one small S3 read each)."""
    failed = [job for job in jobs if job["state"].startswith("finished:") and job["state"] != "finished:0"]
    if not failed:
        return
    for job, record in zip(failed, parallel_map(lambda job: engine_unavailable(ctx, job["id"]), failed)):
        job["engine_unavailable"] = None if isinstance(record, Exception) else record


_NEW_JOB_SECONDS = 60  # a job this young may not have its S3 copy yet: ask the live session instead


def _s3_rows_miss_local(ctx: Context, rows: list[dict]) -> bool:
    """True when a job this machine recorded on the current session is newer than the oldest S3 row but absent
    from the rows (an image without `spec-live` shows a new job in S3 only after the mount syncs).
    Ids already confirmed absent (the live session was asked once) are not asked about again."""
    seen = {row["id"] for row in rows}
    if not seen or len(rows) < 1:
        return True
    oldest = min(seen)  # job ids start with a UTC timestamp
    absent = getattr(ctx, "_s3_absent", ())
    return any(job.session == ctx.state.session and job.id > oldest and job.id not in seen and job.id not in absent
               for job in ctx.state.jobs)


def _newest_local_job_is_new(ctx: Context) -> bool:
    now = time.time()
    return any(job.session == ctx.state.session and 0 <= now - job.started < _NEW_JOB_SECONDS for job in ctx.state.jobs)


def _status_json(job: dict, now: float) -> dict:
    """One job of `status --json`: the original keys, then (additive) engine, exit_code, duration_s, cost_usd,
    cost_source, failure_code, failure_reason. Unknown values are null."""
    result = job.get("result") or {}
    info = failure_info(job)
    out = {key: job.get(key) for key in ("id", "state", "mode", "started_at", "repo", "summary")}
    out["engine"] = job.get("engine")
    if job.get("engine_unavailable"):
        out["engine_unavailable"] = job["engine_unavailable"]
    duration = _job_run_seconds(job, now)
    out.update(exit_code=_job_exit_code(job), duration_s=round(duration, 1) if duration is not None else None,
               cost_usd=result.get("cost_usd") if job.get("engine") == "claude" else None,
               cost_source=result.get("cost_source", "unknown") if job.get("engine") == "claude" else "unknown",
               failure_code=info[0] if info else None, failure_reason=info[1] if info else None)
    return out


def cmd_status(ctx: Context, *, select=None, as_json: bool = False, none_note: str | None = None) -> int:
    """List recent jobs. select: keep only jobs it accepts (among the latest 20). as_json: JSON array on stdout."""
    fresh = ctx.state.session_is_fresh(ctx.cfg.idle_timeout)
    # A job started under a minute ago on this session may have no S3 copy yet: skip the listing that would be thrown away.
    jobs = None if fresh and _newest_local_job_is_new(ctx) else _jobs_from_s3(ctx)
    if jobs is not None and fresh and _s3_rows_miss_local(ctx, jobs):
        # an old image's job has no live copy yet: the live session knows it, and is not asked about these ids by S3 again
        ctx._s3_absent = set(getattr(ctx, "_s3_absent", ())) | {job.id for job in ctx.state.jobs
                                                                  if job.session == ctx.state.session}
        jobs = None
    if jobs is not None:
        jobs = _clean_rows(jobs)
    if jobs is None:
        with ctx.tool_session() as remote:
            jobs = remote.run_json(f"{KR_REMOTE} status")
        jobs = _clean_rows(jobs)
    else:
        say("(From the S3 copy of the job folders; it can lag the live state by a short time.)")
        sessions = {record.id: record.session for record in ctx.state.jobs}
        now = time.time()
        for job in jobs:
            session = sessions.get(job["id"])
            if job["state"] == "stale" and session and session_ended(ctx.state, session, ctx.cfg.idle_timeout, now):
                job["state"] = "stopped"
        if any(job["state"] == "stale" for job in jobs):
            say("stale: no exit code and no recent heartbeat in S3. The job stopped, or the copy is behind; "
                "`kr logs <job>` checks it live.")
    local_engine = {record.id: record.engine for record in ctx.state.jobs}
    for job in jobs:
        engine = job.get("engine") or local_engine.get(job["id"])
        job["engine"] = engine
        job["label"] = f"{job['mode']}/claude" if engine == "claude" and job.get("mode") else job.get("mode") or ""
    if not jobs:
        say("No jobs yet. Start one with `kr run` or `kr exec`.")
    shown = jobs[:20]
    if select is not None:
        shown = [job for job in shown if select(job)]
    _mark_engine_unavailable(ctx, shown)
    if as_json:
        print(json.dumps([_status_json(job, time.time()) for job in shown], indent=2), flush=True)
    elif shown:
        now = time.time()
        width = max([7] + [len(job["label"]) for job in shown])
        reasons = {job["id"]: failure_reason(job) for job in shown}
        why_head = f" {'':<{60 - 7}}WHY" if any(reasons.values()) else ""
        print(f"{'JOB':<6} {'STATE':<12} {'MODE':<{width}} {'AGE':>4} {'TIME':>7} {'COST':>7}  {'REPO':<24} SUMMARY{why_head}", flush=True)
        for job in shown:
            state = state_marker(job.get("engine_unavailable")) or job["state"].replace("finished:", "exit ")
            summary = " ".join(job["summary"].split())[:60]
            cost = cost_text(job.get("result")) if job["state"].startswith("finished:") else "-"
            if job.get("engine") != "claude":
                cost = "-"
            why = reasons[job["id"]]
            tail = f"{summary:<60} {why[:60]}" if why else summary
            print(f"{job['id'][-4:]:<6} {state:<12} {job['label']:<{width}} {_age(job['started_at']):>4} "
                  f"{duration_text(_job_run_seconds(job, now)):>7} {cost:>7}  "
                  f"{(job['repo'] or '')[:24]:<24} {tail}".rstrip(), flush=True)
        total = _day_total(jobs[:20])
        if total:
            print(total, flush=True)
    if select is not None and not shown and none_note:
        say(none_note)
    if not as_json:
        for job in shown:
            note = time_limit_note(job, time.time())
            if note:
                say(note)
    hinted = next((job for job in shown if job.get("engine_unavailable")), None)
    if hinted:  # one line, for the newest job the engine stopped
        print_handoff_hint(hinted["id"], hinted["engine_unavailable"])
    if ctx.state.session_is_fresh(ctx.cfg.idle_timeout):
        say(f"\nCurrent session ...{ctx.state.session[-6:]} is probably still running. End it with: kr stop")
    return 0


MAX_FETCH_BYTES = 2 * 1024**3  # the largest fetch archive kr downloads


def _download_and_extract(ctx: Context, key: str, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "fetch.tar.gz"
        s3 = ctx.s3()
        size = s3.head_object(Bucket=ctx.cfg.bucket, Key=key).get("ContentLength")
        if isinstance(size, int) and size > MAX_FETCH_BYTES:
            raise KrError(f"The fetch archive is {size / 2**20:.0f} MB, over the {MAX_FETCH_BYTES // 2**20} MB limit. "
                          "Fetch fewer or smaller paths.")
        s3.download_file(ctx.cfg.bucket, key, str(archive))
        _extract(archive, dest)
        # Only after a successful unpack: on failure the S3 copy stays for a retry (exchange/ has its own cleanup).
        with contextlib.suppress(Exception):
            s3.delete_object(Bucket=ctx.cfg.bucket, Key=key)


def _link_escapes(root: Path, member: tarfile.TarInfo) -> bool:
    """True when a symlink or hardlink member points outside root."""
    if member.issym():
        target = (root / member.name).parent / member.linkname
    else:
        target = root / member.linkname
    resolved = Path(target).resolve()
    return resolved != root and root not in resolved.parents


def _through_archived_link(member: tarfile.TarInfo, links: set[str]) -> bool:
    """True when a link target walks through another archived link. The link does not exist on disk while the
    members are checked, so a chain like a -> sub/.. and b -> a/.. looks harmless but b ends up outside."""
    base = [] if member.islnk() else [p for p in member.name.split("/") if p not in ("", ".")][:-1]
    parts = base + [p for p in member.linkname.split("/") if p not in ("", ".")]
    return any("/".join(parts[:i]) in links for i in range(1, len(parts)))


_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$", re.IGNORECASE)
# ":" names an NTFS stream (.git::$INDEX_ALLOCATION is the .git folder), the others are not allowed in Windows
# names, and "git~1" is the 8.3 short name of .git.
_WINDOWS_BAD_PART = re.compile(r'[:<>"|?*]|^git~\d+$', re.IGNORECASE)
# On Linux and macOS these are legal names (a:b.py, test_x.py::test_a.ambr): only a Windows laptop refuses them.


def _on_windows() -> bool:
    return sys.platform == "win32"


def _has_git(path: str) -> bool:
    """True when a path has a .git component (any case: the laptop file system may ignore case)."""
    return any(part.rstrip(" .").lower() == ".git" for part in re.split(r"[/\\]", path))


def _check_member(root: Path, member: tarfile.TarInfo, links: set[str]) -> None:
    """Raise KrError unless extracting this member is as safe as the Python 3.12 "data" filter, and it is
    not inside .git (a runtime-written hook or config would run on the laptop)."""
    name = member.name
    parts = [part for part in name.split("/") if part not in ("", ".")]
    bad = (
        _has_git(name) or ((member.issym() or member.islnk()) and _has_git(member.linkname))
        or name.startswith("/") or "\\" in name or "\0" in name or re.match(r"^[A-Za-z]:", name) is not None
        or ".." in parts
        or (_on_windows() and any(_WINDOWS_RESERVED.match(part.rstrip(" .")) or _WINDOWS_BAD_PART.search(part.rstrip(" ."))
                                  for part in parts))
        or member.isdev()  # character/block devices and FIFOs
        or any("/".join(parts[:i]) in links for i in range(1, len(parts)))  # path through an archived link
    )
    if not bad:
        target = (root / name).resolve()
        bad = target != root and root not in target.parents
    if not bad and (member.issym() or member.islnk()):
        link = member.linkname
        bad = link.startswith("/") or "\\" in link or re.match(r"^[A-Za-z]:", link) is not None \
            or _link_escapes(root, member) or _through_archived_link(member, links)
    if bad:
        raise KrError(f"Refusing unsafe path in archive: {name}")
    if member.issym() or member.islnk():
        links.add("/".join(parts))


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    """Fallback for Python < 3.12 (no filter="data"): refuse anything that would land outside dest."""
    root = dest.resolve()
    members = tar.getmembers()
    links: set[str] = set()
    for member in members:
        _check_member(root, member, links)
        member.mode &= 0o755  # no setuid/setgid/sticky or group/other write
    # Members were checked above, so say so: Python 3.12+ warns about extracting without a filter (3.14 changes the
    # default). Interpreters that lack the filter argument entirely just get the plain call.
    extra = {"filter": "fully_trusted"} if hasattr(tarfile, "fully_trusted_filter") else {}
    tar.extractall(dest, members=members, **extra)  # nosec B202 - every member was checked above


def _extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            root, links = dest.resolve(), set()
            for member in tar.getmembers():
                _check_member(root, member, links)
            tar.extractall(dest, filter="data")
        else:
            _safe_extract(tar, dest)


def _check_fetch_paths(paths: list[str]) -> None:
    if any(not p.strip() for p in paths):
        raise KrError("A path to fetch is empty (that would download the whole workspace). Name the files.")


_GIT_BASH_PREFIX = re.compile(
    r"^[A-Za-z]:[\\/](?:Program Files(?: \(x86\))?|Users[\\/][^\\/]+[\\/]AppData[\\/]Local[\\/]Programs)[\\/]Git[\\/](.+)$")
_DRIVE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _normalize_fetch_path(path: str) -> str:
    """Make one `kr fetch` argument usable on the runtime.

    Git Bash on Windows rewrites /mnt/s3files/x to C:/Program Files/Git/mnt/s3files/x; that is mapped back.
    Other drive-letter or UNC paths cannot exist on the runtime and are rejected. A relative path written
    with backslashes only (dir\\file) is converted to slashes; anything else is left as given.
    """
    match = _GIT_BASH_PREFIX.match(path)
    if match:
        return "/" + match.group(1).replace("\\", "/")
    if _DRIVE_PATH.match(path):
        raise KrError(f"{path!r} is a Windows path, but the files are on the Linux runtime. Use a path relative "
                      "to the workspace or an absolute /path. In Git Bash, set MSYS_NO_PATHCONV=1 so "
                      "/mnt/s3files/... is not rewritten to C:/Program Files/Git/...")
    if "\\" in path and "/" not in path:
        return path.replace("\\", "/")
    return path


def _fetch(ctx: Context, remote: Remote, job_id: str, paths: list[str], dest: Path) -> None:
    _check_fetch_paths(paths)
    normalized = [_normalize_fetch_path(p) for p in paths]
    key = f"exchange/{ctx.cfg.developer}/{job_id}/fetch-{uuid.uuid4().hex[:8]}.tar.gz"
    quoted = " ".join(shlex.quote(p) for p in normalized)
    result = remote.run_json(f"{KR_REMOTE} fetch {job_id} {key} -- {quoted}")
    try:
        _download_and_extract(ctx, key, dest)
    except (BotoCoreError, ClientError, tarfile.TarError, OSError, EOFError, zlib.error,
            KeyError, ValueError, RuntimeError) as error:  # KeyError: hardlink to a member the archive lacks
        raise KrError(f"Couldn't download or unpack the files: {error}") from error
    say(f"Downloaded {result.get('bytes', 0) / 1024:.0f} KB into {dest}")
    for missing in result.get("missing") or []:
        say(f"  not found: {missing}")


def cmd_fetch(ctx: Context, paths: list[str], job_ref: str | None, dest: str) -> int:
    _check_fetch_paths(paths)
    paths = [_normalize_fetch_path(p) for p in paths]
    job = ctx.state.find_job(job_ref)
    if any(not p.startswith("/") for p in paths):
        # Workspace files live on that session's local disk.
        with ctx.job_session(job.session) as remote:
            _fetch(ctx, remote, job.id, paths, Path(dest))
    else:
        with ctx.tool_session(job.session) as remote:
            _fetch(ctx, remote, job.id, paths, Path(dest))
    return 0


# ------------------------------------------------------------------ attach / stop / sh


def cmd_attach(ctx: Context, job_ref: str | None, new_session: bool) -> int:
    if job_ref:
        job = ctx.state.find_job(job_ref)
        with ctx.job_session(job.session) as remote:
            workdir = job_workdir(remote, job.id)
        tmux = f"tmux new-session -A -s attach-{job.id[-4:]} -e KIRO_WORKDIR={shlex.quote(workdir)} /app/run.sh"
    else:
        remote = ctx.work_session(new_session, "other")
        tmux = "tmux new-session -A -s kiro /app/run.sh"
    say("Attaching. Detach with Ctrl+B then D; the agent keeps running.")
    remote.interactive(tmux)
    ctx.state.touch_session(remote.session_id)
    ctx.state.save()
    say("Detached. Reattach with: kr attach" + (f" --job {job_ref}" if job_ref else ""))
    return 0


def _unfinished_jobs(ctx: Context, session_id: str) -> list[str]:
    """Tracked jobs of this session with no exit_code in S3. Best effort: unreadable S3 gives []."""
    ids = [job.id for job in ctx.state.jobs if job.session == session_id]
    if not ids:
        return []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            done = list(pool.map(lambda job_id: _exit_code(ctx, job_id) is not None, ids))
    except Exception:  # noqa: BLE001 - only informational
        return []
    return [job_id for job_id, is_done in zip(ids, done, strict=True) if not is_done]


def cmd_stop(ctx: Context, session_id: str | None, all_sessions: bool = False) -> int:
    if all_sessions:
        if session_id:
            raise KrError("Use either --all or --session, not both.")
        from .sessions import stop_all

        return stop_all(ctx)
    if session_id is not None and not session_id.strip():
        raise KrError("The session ID is empty. Leave --session out to stop the current session.")
    target = session_id or ctx.state.session
    if not target:
        say("No current session.")
        if ctx.state.sessions:
            say(f"{len(ctx.state.sessions)} other tracked session(s) may still be running: see `kr sessions`, "
                "or end them with `kr stop --all`.")
        return 0
    running = _unfinished_jobs(ctx, target)
    try:
        stopped = ctx.remote(target).stop()
    except Exception as error:  # noqa: BLE001 - same as stop_all: report and keep the session listed
        if rejected_session_id(error, target):
            say(f"Session ID ...{target[-6:]} is not valid (AWS rejected it: {error}), so it can't be running.")
            ctx.state.forget_session(target)
            _save_after_stop(ctx, "Removed it from local state.")
            return 0
        say(f"Couldn't stop session ...{target[-6:]}: {_why(ctx, error)}\n"
            f"It is still listed. It ends at the idle timeout, or retry: kr stop --session {target}")
        return 1
    say(f"Stopped session ...{target[-6:]}." if stopped else f"Session ...{target[-6:]} had already ended.")
    if stopped and running:
        say(f"{len(running)} job(s) had not finished and were stopped with it: "
            f"{', '.join(job_id[-4:] for job_id in running)}. Their logs are kept; resume with `kr resume`.")
    say("Job logs and pushed branches are kept; workspaces on that session's disk are gone.")
    ctx.state.forget_session(target)
    _save_after_stop(ctx)
    return 0


def _save_after_stop(ctx: Context, done: str | None = None) -> None:
    """Save state once a session is gone. Only the local record can be stale if that fails (as in stop_all)."""
    try:
        ctx.state.save()
    except Exception as error:  # noqa: BLE001
        say(f"Couldn't update the local state: {error}\nThe session is gone; it may still be listed in `kr sessions`.")
    else:
        if done:
            say(done)


def cmd_sh(ctx: Context, command: str) -> int:
    remote = ctx.work_session(mode="other")
    rc, _ = remote.run(command, tty_stdin=True, on_text=lambda text: (sys.stdout.write(text), sys.stdout.flush()))
    return rc
