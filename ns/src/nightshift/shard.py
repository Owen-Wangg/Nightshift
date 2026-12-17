"""ns shard: run one pytest command split by test file across several microVMs.

The split, the command rewriting and the result parsing are pure functions (testable without AWS).
cmd_shard starts one `ns exec` style job per shard, each in its own new session, waits for all of
them, prints one table and ends every session it started.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import re
import shlex
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import pool as warm_pool
from .config import NsError
from .output import say
from .pool import claim, pool_ids
from .remote import new_session_id

WEIGHTS_NAME = ".ns-shard-weights.json"
# Looked at after WEIGHTS_NAME. Same JSON shape; keys may be test ids (pytest-split writes `.test_durations`).
WEIGHT_FALLBACKS = (".test_durations", ".pytest_cache/v/cache/durations")
DEFAULT_TIMEOUT_MINUTES = 60.0
POLL_SECONDS = 5.0
MAX_SHARDS = 32
START_ATTEMPTS = 2  # the first try and one retry
PYTEST_NAMES = {"pytest", "py.test"}
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "build", "dist"}
# pytest options whose next word is a value, never a path.
VALUE_OPTIONS = {"-k", "-m", "-n", "-p", "-c", "-o", "-W", "--ignore", "--ignore-glob", "--deselect", "--rootdir",
                 "--confcutdir", "--maxfail", "--durations", "--durations-min", "--junitxml", "--cov", "--cov-report",
                 "--cov-fail-under", "--tb", "--basetemp", "--import-mode", "--dist", "--numprocesses",
                 "--override-ini", "--log-level", "--timeout", "--color", "--capture", "--cache-dir"}


# ------------------------------------------------------------------ the command


@dataclass
class Located:
    """A shell command split around its pytest invocation."""

    before: list[str]  # tokens up to and including `pytest` (or `python -m pytest`)
    args: list[str]  # the pytest arguments
    after: list[str]  # operator and the rest of the command line
    workdir: str  # directory (relative to where ns runs) pytest starts in, from a leading `cd`


def _is_operator(token: str) -> bool:
    return bool(token) and all(ch in "();<>|&" for ch in token)


def tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError as error:
        raise NsError(f"Can't read the command: {error}") from None


def render(tokens: list[str]) -> str:
    """Tokens back to one shell line: operators as they are, words quoted."""
    return " ".join(token if _is_operator(token) else shlex.quote(token) for token in tokens)


_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_RUNNER_VALUE_OPTIONS = {"--with", "--python", "-p", "--group", "--extra", "--project", "--directory", "--from", "-w"}
_PYTHON = re.compile(r"python[0-9.]*(\.exe)?")


def _pytest_index(words: list[str], offset: int) -> int | None:
    """Index (in the token list; offset is where words start) of pytest in one simple command, or None.
    pytest counts only in command position: the first word, after `env`, `uv run`, `uvx`, `poetry run` and
    `python -m`, behind NAME=value assignments. In `pip install pytest` it is an argument."""
    i = 0
    while i < len(words):
        word, name = words[i], words[i].rsplit("/", 1)[-1]
        if _ASSIGNMENT.match(word):
            i += 1
        elif name in PYTEST_NAMES:
            return offset + i
        elif name == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or _ASSIGNMENT.match(words[i])):
                i += 1
        elif name in ("uv", "poetry", "pipenv", "pdm", "hatch") and i + 1 < len(words) and words[i + 1] == "run":
            i += 2
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in _RUNNER_VALUE_OPTIONS else 1
        elif name == "uvx":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in _RUNNER_VALUE_OPTIONS else 1
        elif _PYTHON.fullmatch(name) and words[i + 1:i + 2] == ["-m"]:
            return offset + i + 2 if words[i + 2:i + 3] == ["pytest"] else None
        else:
            return None
    return None


def locate_pytest(command: str) -> Located:
    tokens = tokenize(command)
    workdir = "."
    start = 0  # first word of the simple command being read
    for i, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        words = tokens[start:i]
        if len(words) == 2 and words[0] == "cd" and token in ("&&", ";"):
            workdir = (Path(workdir) / words[1]).as_posix()
        found = _pytest_index(words, start)
        if found is not None:
            end = next((j for j in range(found + 1, len(tokens)) if _is_operator(tokens[j])), len(tokens))
            return Located(tokens[:found + 1], tokens[found + 1:end], tokens[end:], workdir)
        start = i + 1
    raise NsError("ns shard needs a pytest command, for example: ns shard --jobs 4 -- pytest -q tests")


def split_paths(args: list[str], base: Path) -> tuple[list[str], list[str]]:
    """(options and other words, test paths) of the pytest arguments. A path is an argument that exists
    under base and is not the value of an option. A test id (`file.py::test`) is refused."""
    rest: list[str] = []
    paths: list[str] = []
    skip = False
    for arg in args:
        if skip:
            rest.append(arg)
            skip = False
        elif arg.startswith("-"):
            rest.append(arg)
            skip = arg in VALUE_OPTIONS
        elif "::" in arg and (base / arg.split("::", 1)[0]).exists():
            raise NsError(f"ns shard splits by test file; remove the test id {arg!r} or run it without ns shard.")
        elif (base / arg).exists():
            paths.append(arg)
        else:
            rest.append(arg)
    return rest, paths


def default_paths(base: Path) -> list[str]:
    """What pytest would collect with no path: `testpaths` from pyproject.toml or pytest.ini, else ."""
    for name in ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"):
        try:
            text = (base / name).read_text(encoding="utf-8")
        except OSError:
            continue
        found = re.search(r"^testpaths\s*[=:]\s*(\[[^\]]*\]|.+)$", text, re.MULTILINE | re.DOTALL)
        if found:
            raw = found.group(1)
            words = re.findall(r"""["']([^"']+)["']""", raw) if raw.startswith("[") else raw.split("\n")[0].split()
            words = [word for word in words if (base / word).exists()]
            if words:
                return words
    return ["."]


def is_test_file(name: str) -> bool:
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def find_test_files(base: Path, paths: list[str]) -> list[str]:
    """Test files under the paths, as sorted posix paths relative to base. Explicit files count as given."""
    found: set[str] = set()
    for path in paths:
        target = base / path
        if target.is_file():
            found.add(Path(path).as_posix().removeprefix("./"))
            continue
        for item in target.rglob("*.py"):
            relative = item.relative_to(base)
            if any(part.startswith(".") or part in SKIP_DIRS for part in relative.parts[:-1]):
                continue
            if is_test_file(item.name) and item.is_file():
                found.add(relative.as_posix())
    return sorted(found)


# Each shard is already the split that the Chromium all-file refusal in ns/tests/conftest.py asks for, so a
# shard that happens to get more than MAX_BROWSER_FILES files must not be refused.
SHARD_ENV = "export NS_ALLOW_ALL_BROWSER=1; "


def shard_command(located: Located, rest: list[str], files: list[str], durations: bool = False) -> str:
    """The command one shard runs: the user's command with its paths replaced by this shard's files."""
    extra = ["-rfE"] + (["--durations=0", "--durations-min=0"] if durations else [])
    return render(located.before + rest + extra + files + located.after)


# ------------------------------------------------------------------ the split


def load_weights(candidates: list[Path], explicit: bool = False) -> dict[str, float]:
    """Seconds per test file from the first readable weights file. Keys that are test ids ('f.py::t') add up
    per file. explicit: a missing or broken file is an error instead of being skipped."""
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise TypeError("not a JSON object")
        except (OSError, TypeError, ValueError) as error:
            if explicit:
                raise NsError(f"Can't use the weights file {path}: {error}") from None
            continue
        weights: dict[str, float] = {}
        for key, value in data.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                name = str(key).split("::", 1)[0].replace("\\", "/").removeprefix("./")
                weights[name] = weights.get(name, 0.0) + float(value)
        return weights
    return {}


def estimate_weights(files: list[str], known: dict[str, float], sizes: dict[str, int]) -> dict[str, float]:
    """A weight for every file. Files with no known time get their size times the seconds-per-byte of the
    files that have both; with no known time at all the size itself is the weight."""
    both = [f for f in files if known.get(f, 0) > 0 and sizes.get(f, 0) > 0]
    scale = sum(known[f] for f in both) / sum(sizes[f] for f in both) if both else 1.0
    return {f: known[f] if f in known else max(sizes.get(f, 0), 1) * scale for f in files}


def split_files(files: list[str], weights: dict[str, float], shards: int) -> list[list[str]]:
    """Longest-processing-time-first split: the heaviest file goes to the lightest shard. Deterministic
    (ties by name and by shard number). Never returns an empty shard; the result is sorted per shard."""
    if shards < 1:
        raise ValueError("shards must be at least 1")
    shards = min(shards, len(files)) or 1
    bins: list[list[str]] = [[] for _ in range(shards)]
    loads = [0.0] * shards
    for name in sorted(files, key=lambda f: (-weights.get(f, 0.0), f)):
        target = min(range(shards), key=lambda i: (loads[i], len(bins[i]), i))
        bins[target].append(name)
        loads[target] += weights.get(name, 0.0)
    return [sorted(group) for group in bins if group]


def merge_weights(old: dict[str, float], measured: dict[str, float]) -> dict[str, float]:
    """Measured times replace old ones; files not measured keep theirs."""
    merged = {**old, **measured}
    return {name: round(merged[name], 2) for name in sorted(merged)}


# ------------------------------------------------------------------ results


_SUMMARY = re.compile(r"^=*\s*((?:\d+ [a-z][a-z ]*?(?:, )?)+) in ([\d.]+)s")
_FAILED = re.compile(r"^(FAILED|ERROR) (\S+?)(?: - .*)?\s*$")
_DURATION = re.compile(r"^\s*([\d.]+)s (?:call|setup|teardown)\s+(\S+?)::")


def parse_summary(log: str) -> str:
    """The pytest result line ('2 failed, 10 passed in 3.4s'), or '' when the log has none."""
    for line in reversed(log.splitlines()):
        found = _SUMMARY.match(line.strip())
        if found:
            return f"{found.group(1).strip()} in {found.group(2)}s"
    return ""


def parse_failed_ids(log: str) -> list[str]:
    """Test ids of the FAILED/ERROR lines of pytest's short summary (-rfE), in order, once each."""
    seen: dict[str, None] = {}
    for line in log.splitlines():
        found = _FAILED.match(line.rstrip())
        if found and ("::" in found.group(2) or found.group(2).endswith(".py")):
            seen.setdefault(found.group(2), None)
    return list(seen)


def parse_durations(log: str) -> dict[str, float]:
    """Seconds per test file from `--durations=0` lines ('1.20s call tests/test_a.py::test_x')."""
    totals: dict[str, float] = {}
    for line in log.splitlines():
        found = _DURATION.match(line)
        if found:
            name = found.group(2).replace("\\", "/")
            totals[name] = totals.get(name, 0.0) + float(found.group(1))
    return totals


@dataclass
class ShardResult:
    index: int
    files: list[str]
    state: str = "waiting"  # passed, no tests, failed, not started, timeout, cancelled, error
    code: int | None = None
    job_id: str | None = None
    session: str | None = None
    seconds: float = 0.0
    summary: str = ""
    failed_ids: list[str] = field(default_factory=list)
    durations: dict[str, float] = field(default_factory=dict)
    error: str = ""


NO_TESTS = 5  # pytest: no tests collected (a shard that got only fixture or helper files)


def combine_exit(results: list[ShardResult], interrupted: bool = False) -> int:
    """0 when every shard passed or collected no tests and at least one passed; 130 after Ctrl+C; else 1."""
    if interrupted:
        return 130
    ok = all((r.state == "passed" and r.code == 0) or (r.state == "no tests" and r.code == NO_TESTS)
             for r in results)
    return 0 if results and ok and any(r.state == "passed" for r in results) else 1


def all_failed_ids(results: list[ShardResult]) -> list[str]:
    seen: dict[str, None] = {}
    for result in results:
        for test_id in result.failed_ids:
            seen.setdefault(test_id, None)
    return list(seen)


def format_table(results: list[ShardResult]) -> str:
    rows = [("SHARD", "FILES", "TIME", "RESULT", "PYTEST")]
    for r in results:
        result = r.state if r.code is None else f"{r.state} (exit {r.code})"
        rows.append((str(r.index + 1), str(len(r.files)), f"{r.seconds:.0f}s", result, r.summary or r.error[:60]))
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths)) + "  " + row[4] for row in rows]
    return "\n".join(line.rstrip() for line in lines)


def format_report(results: list[ShardResult], interrupted: bool = False) -> str:
    code = combine_exit(results, interrupted)
    text = format_table(results)
    failed = all_failed_ids(results)
    if failed:
        text += f"\n\nFailed tests ({len(failed)}):\n" + "\n".join(f"  {test_id}" for test_id in failed)
    bad = [r for r in results if r.state not in ("passed", "failed")]
    if bad:
        text += "\n\nShards that did not finish:\n" + "\n".join(
            f"  shard {r.index + 1}: {r.state}" + (f": {r.error}" if r.error else "") for r in bad)
    return text + f"\n\nns shard: {'PASSED' if code == 0 else 'FAILED'} (exit {code})"


# ------------------------------------------------------------------ running


class SessionRegistry:
    """The sessions this run started. Only these are ever stopped."""

    def __init__(self, ctx, keep: bool, repo: str | None = None):
        self.ctx = ctx
        self.keep = keep
        self.repo = repo  # slug of the repository being tested: pool sessions warmed for it come first
        self.lock = threading.Lock()
        self.live: set[str] = set()
        self.pooled: set[str] = set()  # warm pool sessions this run took: released, never stopped
        self.use_pool = bool(pool_ids())  # read once: no pool, no per-shard lookups

    def new(self) -> str:
        session = claim(self.ctx, repo=self.repo) if self.use_pool else None  # an idle warm pool session first
        with self.lock:
            if session:
                self.pooled.add(session)
                self.ctx.state.save()
                return session
            session = new_session_id(self.ctx.cfg.developer)
            self.live.add(session)
            self.ctx.state.track_session(session, "exec")
            self.ctx.state.save()
        return session

    def is_pooled(self, session: str) -> bool:
        with self.lock:
            return session in self.pooled

    def recorded(self, session: str) -> None:
        """The job is recorded on the session: restart the claim window so no other run takes it meanwhile."""
        if self.is_pooled(session):
            with contextlib.suppress(Exception):  # only a shorter claim window is lost
                warm_pool.refresh(session)

    def holding(self, session: str):
        """Keep a pooled session's claim alive while its start step (import, upload) runs."""
        return warm_pool.keep_claimed(session) if self.is_pooled(session) else contextlib.nullcontext()

    def stop(self, session: str, healthy: bool = True, passed: bool | None = None) -> None:
        """Release or stop a session this run used. A pooled session whose shard passed or failed goes back to
        the pool, free to claim at once. Any other pooled session is dropped from the pool and stopped: it may
        be dead or still run a job, and refreshing its idle time would make it look alive.
        A cold session goes to the pool only when its shard passed (passed defaults to healthy): a failed run
        leaves its files behind and the next job would reuse them."""
        passed = healthy if passed is None else passed
        with self.lock:
            if session in self.pooled:
                self.pooled.discard(session)
                if healthy:
                    self.ctx.state.track_session(session)  # back to the pool, idle time restarts
                    self.ctx.state.save()
                    with contextlib.suppress(Exception):  # the claim window then ends by itself
                        warm_pool.release(session)
                    return
                unhealthy = True
            else:
                unhealthy = False
            if not unhealthy and session not in self.live:
                return
            if not unhealthy and passed and self.use_pool and not self.keep and self._to_pool(session):
                self.live.discard(session)
                return
            self.live.discard(session)
        if unhealthy:
            with contextlib.suppress(Exception):  # pool.json is only a hint; the stop below matters
                warm_pool.forget([session])
        try:
            self.ctx.remote(session).stop()
        except Exception as error:  # noqa: BLE001 - report, keep going: the other sessions must still be stopped
            say(f"Couldn't stop session ...{session[-6:]}: {error}\nRun: ns stop --session {session}")
            return
        with self.lock:
            self.ctx.state.forget_session(session)
            try:
                self.ctx.state.save()
            except Exception as error:  # noqa: BLE001 - only the local record is stale
                say(f"Couldn't update the local state: {error}")

    def _to_pool(self, session: str) -> bool:
        """Give a healthy cold session of this run to the pool (its workspace is ready) instead of stopping it,
        unless the pool is full. Called with the lock held. False means: stop it as before."""
        try:
            if len(pool_ids()) >= warm_pool.MAX_POOL:
                return False
            warm_pool.add(session, self.repo)
            self.ctx.state.track_session(session)  # idle time restarts
            self.ctx.state.save()
            return True
        except Exception:  # noqa: BLE001 - any problem: stop the session as before
            with contextlib.suppress(Exception):
                warm_pool.forget([session])
            return False

    def stop_all(self) -> None:
        with self.lock:
            sessions = sorted(self.live)
        if self.keep:
            for session in sessions:
                say(f"Session kept running (and billing): ns stop --session {session}")
            return
        for session in sessions:
            self.stop(session)


class Run:
    """What the shard workers share."""

    def __init__(self, ctx, root: Path, repo: dict, subdir: str | None, history: bool, timeout: float,
                 sessions: SessionRegistry, poll: float = POLL_SECONDS):
        self.ctx, self.root, self.repo, self.subdir, self.history = ctx, root, repo, subdir, history
        self.timeout, self.sessions, self.poll = timeout, sessions, poll
        self.cancel = threading.Event()
        self.snapshots = None  # commands.SharedSnapshots: one snapshot for all shards (set by cmd_shard)


def _start_shard(run: Run, result: ShardResult, command: str) -> None:
    """Start the shard's job in a new session; retry once in a fresh session. Raises NsError when both fail."""
    from . import commands as c

    last: Exception | None = None
    for attempt in range(START_ATTEMPTS):
        if run.cancel.is_set():
            raise NsError("cancelled")
        session = run.sessions.new()
        result.session, result.job_id = session, c.new_job_id()
        try:
            remote = run.ctx.remote(session)
            # Boot the microVM while the snapshot is built and uploaded (a remote that cannot wake has nothing to boot).
            waker = c._BackgroundWake(remote) if hasattr(remote, "wake") else None
            command = SHARD_ENV + command.removeprefix(SHARD_ENV)
            spec = {"mode": "exec", "command": command, "repo": run.repo, "subdir": run.subdir}
            with run.sessions.holding(session):  # a parallel claim must not take it while the import runs
                c._import_changes(run.ctx, remote, run.root, result.job_id, run.repo, run.history,
                                 shared=run.snapshots)
                if waker:
                    waker.join()
                c._start_recorded(run.ctx, remote, result.job_id, "exec", run.repo["slug"], command, spec)
            run.sessions.recorded(session)
            return
        except Exception as error:  # noqa: BLE001 - any failure to start is retried, then reported
            last = error
            if run.sessions.is_pooled(session):
                _cancel_job(run, result)  # the job may have started before the error
            run.sessions.stop(session, healthy=False)
            if attempt + 1 < START_ATTEMPTS and not run.cancel.is_set():
                say(f"Shard {result.index + 1} didn't start ({error}); trying once more in a new session.")
    raise NsError(str(last))


def _wait_exit(run: Run, result: ShardResult) -> str | None:
    """The job's exit code once S3 has it. None when cancelled, "timeout" or "dead" when it will never come."""
    from . import commands as c

    began, deadline = time.time(), time.monotonic() + run.timeout * 60
    suspect, errors = False, 0
    remote = run.ctx.remote(result.session)
    while not run.cancel.is_set():
        try:
            code = c._exit_code(run.ctx, result.job_id)
            errors = 0
            if code is not None:
                return code.strip()
            if c.looks_dead(run.ctx, c.SessionStates(remote), result.job_id, began):
                if suspect:
                    return "dead"
                suspect = True
            else:
                suspect = False
        except Exception as error:  # noqa: BLE001 - S3 and AWS errors; give up after several in a row
            errors += 1
            if errors >= c.FAN_MAX_READ_ERRORS:
                raise NsError(f"Couldn't read the job state: {error}") from None
        if time.monotonic() >= deadline:
            return "timeout"
        run.cancel.wait(run.poll)
    return None


def _read_log(run: Run, job_id: str, session: str | None = None) -> str:
    """output.log of a finished job. The session is still up, so read the file there first: the S3 copy of a file
    that changed recently can lag by a minute or more (the mount exports it late), which left the durations and
    the pytest summary out. Fall back to S3, read until it shows pytest's last line or stops growing."""
    from . import commands as c
    from .extras import JOB_ID, JOBS_DIR

    if session and JOB_ID.match(job_id):
        try:
            rc, out = run.ctx.remote(session).run(f"tail -c 4000000 {JOBS_DIR}/{job_id}/output.log")
            # The job has exited, so the session copy is whole: a run without a pytest summary (collection
            # error, kill, crash) needs no S3 polling either.
            if isinstance(out, str) and (parse_summary(out) or (rc == 0 and out.strip())):
                return out
        except Exception as error:  # noqa: BLE001 - the S3 copy below is the fallback
            say(f"Reading the log from the session failed ({error}); using the S3 copy.")

    s3, bucket = run.ctx.s3(), run.ctx.cfg.bucket
    key = c.job_prefix(run.ctx.cfg.developer, job_id) + "output.log"
    with contextlib.suppress(Exception):  # output.log below is the fallback
        # output-final.log is put before the exit code: when it holds the pytest summary, no polling is needed
        final = c._final_log(s3, bucket, c.job_prefix(run.ctx.cfg.developer, job_id))
        if final and parse_summary(final[0]):
            return final[0]
    log, previous = "", None
    for _ in range(8):
        log = c._s3_text(s3, bucket, key) or ""
        if parse_summary(log) or log == previous:
            break
        previous = log
        time.sleep(min(3.0, run.poll))
    return log


def _cancel_job(run: Run, result: ShardResult) -> None:
    from .extras import cancel_script

    if result.session and result.job_id:
        try:
            run.ctx.remote(result.session).run(cancel_script(result.job_id))
        except Exception as error:  # noqa: BLE001 - best effort; the session is stopped next
            say(f"Couldn't cancel job {result.job_id[-4:]}: {error}")


def run_shard(run: Run, result: ShardResult, command: str, durations: bool) -> ShardResult:
    """One worker: start, wait, collect, stop the session. Never raises."""
    began = time.monotonic()
    started = False
    try:
        _start_shard(run, result, command)
        started = True
        say(f"Shard {result.index + 1}: job {result.job_id[-4:]} started ({len(result.files)} files).")
        code = _wait_exit(run, result)
        if code is None:
            result.state = "cancelled"
        elif code in ("timeout", "dead"):
            result.state = code
            result.error = ("no exit code after " + f"{run.timeout:g} min" if code == "timeout"
                            else "no exit code and no heartbeat; the job looks dead")
            if code == "timeout":
                _cancel_job(run, result)
        else:
            from . import commands as c

            result.code = c.exit_status(code)
            log = _read_log(run, result.job_id, result.session)
            result.summary, result.failed_ids = parse_summary(log), parse_failed_ids(log)
            result.durations = parse_durations(log) if durations else {}
            if result.code == NO_TESTS:
                result.state, result.summary = "no tests", result.summary or "no tests collected"
            else:
                result.state = "passed" if result.code == 0 else "failed"
    except NsError as error:
        result.state = "cancelled" if run.cancel.is_set() else "error" if started else "not started"
        result.error = str(error)
    except Exception as error:  # noqa: BLE001 - one broken shard must not hide the others
        result.state, result.error = "error", f"{type(error).__name__}: {error}"
    finally:
        result.seconds = time.monotonic() - began
        if result.session and not run.sessions.keep:
            healthy = result.state in ("passed", "failed")
            if not healthy and result.state != "timeout" and run.sessions.is_pooled(result.session):
                _cancel_job(run, result)  # a pooled session outlives this run: no stray job may stay on it
            run.sessions.stop(result.session, healthy, result.state == "passed")
    return result


def plan(command: str, jobs: int, cwd: Path, weights_file: str | None, root: Path):
    """(located, rest, groups, base, weights): everything that doesn't need AWS."""
    located = locate_pytest(command)
    base = (cwd / located.workdir).resolve()
    rest, paths = split_paths(located.args, base)
    files = find_test_files(base, paths or default_paths(base))
    if not files:
        raise NsError(f"No test files (test_*.py or *_test.py) found under {', '.join(paths or default_paths(base))}.")
    if weights_file:
        known = load_weights([Path(weights_file)], explicit=True)
    else:
        names = (WEIGHTS_NAME, *WEIGHT_FALLBACKS)
        known = load_weights([d / n for d in dict.fromkeys((base, root)) for n in names])
    sizes = {f: (base / f).stat().st_size for f in files}
    weights = estimate_weights(files, known, sizes)
    return located, rest, split_files(files, weights, jobs), base, known


def cmd_shard(ctx, jobs: int, command: str, history: bool = False, weights_file: str | None = None,
              write_weights: str | None = None, timeout_minutes: float = DEFAULT_TIMEOUT_MINUTES,
              keep_sessions: bool = False) -> int:
    from . import commands as c
    from .gitlocal import repo_root

    if not 1 <= jobs <= MAX_SHARDS:
        raise NsError(f"--jobs must be between 1 and {MAX_SHARDS}.")
    if not timeout_minutes > 0:
        raise NsError("--timeout must be more than 0 minutes.")
    if not command.strip():
        raise NsError("The command is empty.")
    root = repo_root()
    located, rest, groups, base, _ = plan(command, jobs, Path.cwd(), weights_file, root)
    if len(groups) < jobs:
        say(f"Only {sum(len(g) for g in groups)} test file(s): using {len(groups)} shard(s) instead of {jobs}.")
    durations = write_weights is not None
    repo = c._exec_repo(ctx, root)
    results = [ShardResult(i, group) for i, group in enumerate(groups)]
    commands = [shard_command(located, rest, group, durations) for group in groups]
    sessions = SessionRegistry(ctx, keep_sessions, repo.get("slug"))
    run = Run(ctx, root, repo, c._subdir(root), history, timeout_minutes, sessions)
    run.snapshots = c.SharedSnapshots(ctx, root, f"shard-{c.new_job_id()}")
    ctx.s3()  # create the client before the threads share the AWS session
    say(f"Starting {len(groups)} shard(s), each in its own microVM (a cold start takes about 25 s).")
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(groups))
    futures = [pool.submit(run_shard, run, r, cmd, durations) for r, cmd in zip(results, commands)]
    interrupted = False
    try:
        pending = set(futures)
        while pending:
            _, pending = concurrent.futures.wait(pending, timeout=1.0)
    except KeyboardInterrupt:
        interrupted = True
        say("\nInterrupted: cancelling every shard and stopping the sessions this run started.")
        run.cancel.set()
        try:
            list(pool.map(lambda r: _cancel_job(run, r), [r for r in results if r.job_id and r.state == "waiting"]))
        except KeyboardInterrupt:
            say("Interrupted again: stopping the sessions now.")
    finally:
        if interrupted:
            run.cancel.set()
        pool.shutdown(wait=not interrupted, cancel_futures=True)
        sessions.stop_all()
    print(format_report(results, interrupted), flush=True)
    _print_handoff_hints(ctx, results)
    if write_weights is not None:
        _write_weights(Path(write_weights) if write_weights else base / WEIGHTS_NAME, results)
    return combine_exit(results, interrupted)


def _print_handoff_hints(ctx, results: list[ShardResult]) -> None:
    """One hint line per ended, failed shard job whose engine stopped it. Never prompts, never switches engines."""
    from . import commands as c

    for result in results:
        if result.job_id and result.code not in (None, 0) and (record := c.engine_unavailable(ctx, result.job_id)):
            c.print_handoff_hint(result.job_id, record)


def _write_weights(path: Path, results: list[ShardResult]) -> None:
    measured: dict[str, float] = {}
    for result in results:
        measured.update(result.durations)
    if not measured:
        say(f"No durations in the logs, so {path} was not changed.")
        return
    old = load_weights([path])
    path.write_text(json.dumps(merge_weights(old, measured), indent=1) + "\n", encoding="utf-8")
    say(f"Wrote {len(measured)} measured file time(s) to {path}.")
