"""Developer configuration and local state, kept in ~/.nightshift/."""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import MISSING, asdict, dataclass, field, fields
from pathlib import Path


class NsError(Exception):
    """An error with a message meant for the user (no traceback)."""


def progress_stream():
    """Where progress lines go: stderr, except on Windows where they go to stdout.

    Windows PowerShell 5.1 turns every native stderr line into a NativeCommandError record and
    marks the command as failed, even when ns exits 0. Real errors still go to stderr.
    NS_PROGRESS=stdout or NS_PROGRESS=stderr overrides the default.
    """
    choice = os.environ.get("NS_PROGRESS", "").lower()
    if choice not in ("stdout", "stderr"):
        choice = "stdout" if sys.platform == "win32" else "stderr"
    return sys.stdout if choice == "stdout" else sys.stderr


def pool_topup_enabled() -> bool:
    """The pool refills itself after a claim unless NS_POOL_TOPUP is 0, false, no or off."""
    return os.environ.get("NS_POOL_TOPUP", "").strip().lower() not in ("0", "false", "no", "off")


def new_config_dir() -> Path:
    return Path.home() / ".nightshift"


def legacy_config_dir() -> Path:
    return Path.home() / ".kiro-remote"


def config_dir() -> Path:
    """NS_CONFIG_DIR, else ~/.nightshift if it has config.json, else the legacy ~/.kiro-remote (when it has
    config.json or ~/.nightshift is absent), else ~/.nightshift."""
    override = os.environ.get("NS_CONFIG_DIR")
    if override:
        return Path(override)
    new, old = new_config_dir(), legacy_config_dir()
    if (new / "config.json").exists():
        return new
    # An empty ~/.nightshift (a stray mkdir) must not hide a legacy config.
    if old.exists() and ((old / "config.json").exists() or not new.exists()):
        return old
    return new


IDLE_TIMEOUT_RANGE = (60, 28800)  # seconds; the same bounds as the developer template
_CONFIG_TEXT_KEYS = ("region", "prefix", "developer", "github_user", "bucket", "runtime_arn", "stack")


def _check_config_types(path: Path, data: dict) -> None:
    """Fail with a message naming the key when a value has the wrong type, instead of crashing later."""
    bad = [key for key in _CONFIG_TEXT_KEYS if not isinstance(data.get(key), str)]
    if "profile" in data and data["profile"] is not None and not isinstance(data["profile"], str):
        bad.append("profile")
    timeout = data.get("idle_timeout", 3600)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not IDLE_TIMEOUT_RANGE[0] <= timeout <= IDLE_TIMEOUT_RANGE[1]:
        bad.append("idle_timeout")
    engines = data.get("engines")
    if engines is not None and not (isinstance(engines, list) and all(e in ("kiro", "claude") for e in engines)):
        bad.append("engines")
    empty = [key for key in ("region", "bucket", "runtime_arn") if isinstance(data.get(key), str) and not data[key].strip()]
    if empty:
        raise NsError(f"{path} has an empty value for {', '.join(empty)}, so it looks corrupt. Move it aside (for example to config.json.bad) and run `ns onboard` again; if the stack still exists, add --takeover.")
    if bad:
        raise NsError(f"{path} has a wrong value for {', '.join(bad)}. Move it aside (for example to config.json.bad) and run `ns onboard` again; if the stack still exists, add --takeover.")


@dataclass
class Config:
    profile: str | None
    region: str
    prefix: str
    developer: str
    github_user: str
    bucket: str
    runtime_arn: str
    stack: str
    idle_timeout: int = 3600
    engine: str | None = None  # saved default agent engine (ns engine); None means the built-in default (claude)
    engines: list[str] | None = None  # engines this developer set up at onboard; None (older config) means all
    engine_notice_shown: bool = False  # the one-time "default engine changed to claude" notice was printed

    @classmethod
    def load(cls) -> Config:
        path = config_dir() / "config.json"
        if not path.exists():
            raise NsError("ns isn't set up on this machine yet. Run `ns onboard` (see the README).")
        try:
            # utf-8-sig: Windows editors and PowerShell 5.1 add a byte order mark to files they save.
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            raise NsError(f"{path} is unreadable or corrupt. Move it aside (for example to config.json.bad) and run `ns onboard` again; if the stack still exists, add --takeover.") from None
        if not isinstance(data, dict):
            raise NsError(f"{path} is corrupt. Move it aside (for example to config.json.bad) and run `ns onboard` again; if the stack still exists, add --takeover.")
        known = {f.name for f in fields(cls)}
        missing = [f.name for f in fields(cls) if f.default is MISSING and f.name not in data]
        if missing:
            raise NsError(f"{path} is missing {', '.join(missing)}. Move it aside (for example to config.json.bad) and run `ns onboard` again; if the stack still exists, add --takeover.")
        _check_config_types(path, data)
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> Path:
        path = config_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(asdict(self), indent=2) + "\n")
        return path


ENGINES = ("claude", "kiro")
DEFAULT_ENGINE = "claude"
CLAUDE_MODELS = {"sonnet": "us.anthropic.claude-sonnet-5-5", "haiku": "us.anthropic.claude-haiku-5-5",
                 "opus": "us.anthropic.claude-opus-5-5"}


def claude_model(model: str | None) -> str | None:
    """--model for the claude engine as the full model id; None stays None (the runtime default, sonnet).
    Only the three allowed models pass, by alias or full id."""
    if model is None:
        return None
    value = model.strip()
    if value.lower() in CLAUDE_MODELS:
        return CLAUDE_MODELS[value.lower()]
    if value in CLAUDE_MODELS.values():
        return value
    raise NsError(f"The claude engine can't use model {model!r}. Use sonnet, haiku or opus "
                  f"({', '.join(CLAUDE_MODELS.values())}).")


STOPPED_EXIT = 125  # ns logs, ns wait and ns run: no job failed but the job's session ended before it finished (failed: 1)


def _check_engine(value: object, where: str) -> str:
    if not isinstance(value, str) or value.strip().lower() not in ENGINES:
        raise NsError(f"{where} is {value!r}; the engine must be one of: {', '.join(ENGINES)}.")
    return value.strip().lower()


def saved_engine() -> str | None:
    """The engine saved by `ns engine` in config.json, or None when none is saved or the file is unreadable."""
    try:
        data = json.loads((config_dir() / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    value = data.get("engine") if isinstance(data, dict) else None
    return _check_engine(value, "The saved engine in config.json") if value is not None else None


def _only_engine() -> str | None:
    """The one engine a developer set up at onboard (config.json "engines" holds exactly one), else None."""
    try:
        data = json.loads((config_dir() / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None
    engines = data.get("engines") if isinstance(data, dict) else None
    if isinstance(engines, list) and len(engines) == 1 and engines[0] in ENGINES:
        return engines[0]
    return None


def default_engine() -> tuple[str, str]:
    """The engine used without --engine and where it comes from: NS_ENGINE, config.json (the saved default, else
    the only engine set up at onboard) or the built-in default."""
    env = os.environ.get("NS_ENGINE", "").strip()
    if env:
        return _check_engine(env, "$NS_ENGINE"), "$NS_ENGINE"
    saved = saved_engine()
    if saved:
        return saved, f"saved in {config_dir() / 'config.json'}"
    only = _only_engine()
    if only:
        return only, "the only engine set up by ns onboard"
    return DEFAULT_ENGINE, "built-in default"


def resolve_engine(flag: str | None) -> str:
    """--engine, else NS_ENGINE, else the saved default, else claude (kiro before this default changed)."""
    if flag:
        return _check_engine(flag, "--engine")
    engine, source = default_engine()
    if source == "built-in default":
        _default_changed_notice()
    return engine


DEFAULT_CHANGED_NOTICE = ("ns: the default engine is now claude (Claude Code on Amazon Bedrock). "
                          "Run `ns engine kiro` to switch back to Kiro. This notice is shown once.")


def _default_changed_notice() -> None:
    """Tell an existing user, once, that the built-in default engine changed. Never fails the command."""
    path = config_dir() / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("engine_notice_shown") or data.get("engine"):
            return
        data["engine_notice_shown"] = True
        atomic_write(path, json.dumps(data, indent=2) + "\n")
    except (OSError, ValueError, RecursionError):
        return  # no settings yet, or unreadable: say nothing, and don't write
    print(DEFAULT_CHANGED_NOTICE, file=sys.stderr)


def developer_engines(cfg: Config) -> tuple[str, ...]:
    """The engines this developer set up. Settings from before the choice existed mean both."""
    engines = getattr(cfg, "engines", None)
    return tuple(engines) if engines else ENGINES


_URL = re.compile(r"""["']?https?://[^\s"')]+["']?""")


def strip_urls(text: str) -> str:
    """text without raw endpoint URLs (bucket and key paths): they explain nothing to the reader."""
    return _URL.sub("the AWS endpoint", text)


def engine_not_set_up(engine: str) -> NsError:
    """The error for an engine the developer did not set up at onboard, with the command that adds it."""
    fix = "ns keys" if engine == "kiro" else "ns onboard"
    return NsError(f"The {engine} engine isn't set up for you. Run `{fix}` to add it, "
                   f"or use the other engine.")


def require_engine_set_up(cfg: Config, engine: str) -> None:
    if engine not in developer_engines(cfg):
        raise engine_not_set_up(engine)


def save_engine(engine: str) -> Path:
    """Save the default engine, keeping the other keys of config.json as they are."""
    engine = _check_engine(engine, "The engine")
    path = config_dir() / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise NsError("ns isn't set up on this machine yet. Run `ns onboard` first; then `ns engine` can save "
                      "the default.") from None
    except (OSError, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise NsError(f"{path} is unreadable or corrupt, so ns won't change it. See `ns doctor`.")
    data["engine"] = engine
    atomic_write(path, json.dumps(data, indent=2) + "\n")
    return path


def atomic_write(path: Path, text: str) -> None:
    """Write text to path so a reader never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())  # a crash after the replace must not leave an empty file
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:  # Windows: another process has the target open
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_bytes(path: Path, data: bytes, mode: int | None = None) -> None:
    """Like atomic_write for raw bytes; mode (permission bits) is set before the file appears under its name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:  # Windows: another process has the target open
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _lock_token(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _unlink_if_token(path: Path, token: str | None) -> None:
    """Remove the lock file only while it still holds token, so a live lock of another process stays."""
    if token is not None and _lock_token(path) == token:
        for attempt in range(5):
            try:
                path.unlink(missing_ok=True)
                return
            except PermissionError:  # Windows: another process has the file open for a moment
                time.sleep(0.05 * (attempt + 1))


def _dir_writable(directory: Path) -> bool:
    """Whether a new file can be created in directory, found by creating one.

    os.access is unreliable for directories on Windows (it ignores ACLs). A probe with a different
    name also tells a read-only folder apart from Windows lock contention, where only the lock file
    itself is refused while another process deletes it. Unknown errors count as writable, so the
    caller keeps its normal wait-and-time-out behavior.
    """
    # One create attempt, not tempfile.mkstemp: on Windows mkstemp retries PermissionError up to
    # TMP_MAX (2**31 - 1) times whenever os.access says the folder is writable, which is exactly
    # the ACL case this probe exists for, so it would spin for a very long time.
    name = directory / f".ns-probe-{secrets.token_hex(8)}"
    try:
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except PermissionError:
        return False
    except OSError:
        return True
    os.close(fd)
    try:
        os.unlink(name)
    except OSError:
        pass
    return True


@contextmanager
def file_lock(path: Path, timeout: float = 10.0, stale: float = 5.0) -> Iterator[None]:
    """Cross-process lock using an exclusively created lock file (works on Windows and POSIX).

    The file holds a random token. A holder removes the file only if the token is still its own, and a
    process that finds the lock stale removes it only if the token it judged stale is still there.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    mine = secrets.token_hex(16)
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, mine.encode())
            finally:
                os.close(fd)
            break
        except (FileExistsError, PermissionError) as error:
            if isinstance(error, PermissionError) and not path.exists() and not _dir_writable(path.parent):
                raise  # the directory isn't writable: waiting won't help
            # Windows raises PermissionError while another process has the lock file open and it is
            # being deleted or replaced (no FILE_SHARE_DELETE). That is contention: retry.
            try:
                if time.time() - path.stat().st_mtime > stale:
                    seen = _lock_token(path)  # left behind by a crashed process
                    if seen is not None and time.time() - path.stat().st_mtime > stale:
                        _unlink_if_token(path, seen)
                        if not path.exists():
                            continue
                    # Still there (unreadable, or can't be removed): wait and time out below, don't spin.
            except OSError:
                pass
            if time.monotonic() > deadline:
                if isinstance(error, PermissionError) and not path.exists():
                    raise  # a real permission problem, not a held lock
                raise NsError(f"Another ns command is holding {path}. Try again in a moment.") from None
            time.sleep(0.05)
    try:
        yield
    finally:
        _unlink_if_token(path, mine)


@dataclass
class JobRecord:
    id: str
    session: str
    mode: str
    repo: str | None
    summary: str
    started: float
    engine: str = "kiro"  # which agent engine ran the job (records from before engines have no such key)


MAX_JOBS = 100
MAX_SESSIONS = 100
MAX_STOPPED = 200  # more than MAX_SESSIONS, so a session forgotten by `ns stop --all` is never brought back
SESSION_MAX_SECONDS = 8 * 3600  # sessions.py imports this
SESSION_MODES = ("run", "exec", "fan", "other")


def _cap_jobs(jobs: list, now: float | None = None) -> list:
    """Keep the newest MAX_JOBS records, but never drop one that may still run. Records carry no exit code, so
    a job started within SESSION_MAX_SECONDS counts as possibly running (no session lives longer): only older
    records are evicted, oldest first. A running job that fell out would make its VM look idle to `claim`."""
    if len(jobs) <= MAX_JOBS:
        return jobs
    cutoff = (time.time() if now is None else now) - SESSION_MAX_SECONDS
    recent = [job for job in jobs if job.started >= cutoff]
    old = [job for job in jobs if job.started < cutoff]
    return old[len(old) - max(MAX_JOBS - len(recent), 0):] + recent


@dataclass
class SessionRecord:
    """A session ns started. mode is the command that started it: run, exec, fan, or other (attach, sh, lookups)."""

    id: str
    started: float
    last_used: float
    mode: str = "run"


def _finite(value: object) -> bool:
    """True for a real number float() can hold. math.isfinite(10**400) raises OverflowError."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _number(value: object, default: float = 0.0) -> float:
    return float(value) if _finite(value) else default


def _job_types_ok(job: dict) -> bool:
    return (all(isinstance(job[key], str) for key in ("id", "session", "mode", "summary"))
            and (job["repo"] is None or isinstance(job["repo"], str))
            and _finite(job["started"]))


_SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{32,255}")  # what InvokeAgentRuntime accepts


def valid_session_id(session_id: str) -> bool:
    """True if AWS would accept this as a runtimeSessionId (33 to 256 characters)."""
    return _SESSION_ID_RE.fullmatch(session_id) is not None


@dataclass
class State:
    """Which session is current and which jobs this machine started.

    Several ns processes can run at once, so save() merges with what is on disk
    under a lock instead of overwriting it.
    """

    session: str | None = None
    session_used: float = 0.0
    jobs: list[JobRecord] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    sessions: list[SessionRecord] = field(default_factory=list)
    _session_changed: bool = field(default=False, repr=False, compare=False)
    _forgot_current: bool = field(default=False, repr=False, compare=False)  # forget_session cleared session
    _unreadable: bool = field(default=False, repr=False, compare=False)  # the file exists but couldn't be read

    @classmethod
    def _path(cls) -> Path:
        return config_dir() / "state.json"

    @classmethod
    def load(cls) -> State:
        path = cls._path()
        if not path.exists():
            return cls()
        text = None
        for attempt in range(5):
            try:
                text = path.read_text(encoding="utf-8-sig")  # tolerate a BOM
                break
            except PermissionError:  # Windows: a concurrent os.replace holds the file for a moment
                time.sleep(0.05 * (attempt + 1))
            except FileNotFoundError:
                return cls()
            except UnicodeDecodeError:
                text = "\0"  # damaged: handled as a parse error below
                break
            except OSError:
                break
        if text is None:
            # Unreadable right now; not proven damaged, so leave the file where it is. save() must not
            # overwrite what it could not read.
            state = cls()
            state._unreadable = True
            return state
        try:
            data = json.loads(text)
            data.get("jobs")  # raises AttributeError unless this is a JSON object
        except (ValueError, AttributeError, RecursionError):
            # Only a cache of recent jobs; set the damaged file aside and start fresh.
            try:
                try:
                    again = path.read_text(encoding="utf-8-sig")
                except UnicodeDecodeError:
                    again = text = "\0"
                if again == text:  # not replaced by a writer since we read it
                    os.replace(path, path.with_suffix(".json.bad"))
            except OSError:
                pass
            return cls()
        required = {f.name for f in fields(JobRecord) if f.default is MISSING}
        jobs = []
        dropped = 0
        raw_jobs = data.get("jobs")
        for job in raw_jobs if isinstance(raw_jobs, list) else []:
            if isinstance(job, dict) and required <= job.keys() and _job_types_ok(job):
                engine = job.get("engine")
                jobs.append(JobRecord(**{k: job[k] for k in required},
                                      engine=engine if engine in ENGINES else "kiro"))
            else:
                dropped += 1
        if dropped:
            print(f"ns: ignored {dropped} damaged job record(s) in {path}", file=progress_stream())
        raw_stopped = data.get("stopped")
        stopped = [s for s in raw_stopped if isinstance(s, str)] if isinstance(raw_stopped, list) else []
        session = data.get("session") if isinstance(data.get("session"), str) else None
        session_used = _number(data.get("session_used"))
        sessions: list[SessionRecord] = []
        raw_sessions = data.get("sessions")
        for item in raw_sessions if isinstance(raw_sessions, list) else []:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] not in stopped \
                    and all(item["id"] != known.id for known in sessions):
                mode = item.get("mode")
                started = _number(item.get("started"))
                sessions.append(SessionRecord(item["id"], started, _number(item.get("last_used"), started),
                                              mode if mode in SESSION_MODES else "other"))
        if session and session not in stopped and all(session != known.id for known in sessions):
            # A state file from before sessions were tracked: the current session is the only one it knows.
            # Its real start is unknown (session_used is the last use): the oldest job on it, else 0 (unknown).
            started = min((j.started for j in jobs if j.session == session and j.started > 0), default=0.0)
            sessions.append(SessionRecord(session, started, session_used, "other"))
        return cls(session=session, session_used=session_used, jobs=jobs, stopped=stopped, sessions=sessions)

    def malformed_sessions(self) -> list[str]:
        """Tracked session ids AWS would reject. They are kept (not dropped) so `ns stop` can remove them."""
        return [r.id for r in self.sessions if not valid_session_id(r.id)]

    def _payload(self) -> dict:
        return {"session": self.session, "session_used": self.session_used,
                "jobs": [asdict(job) for job in self.jobs], "stopped": self.stopped,
                "sessions": [asdict(record) for record in self.sessions]}

    def _refuse_to_overwrite_unreadable(self, path: Path) -> None:
        """Called on the state just loaded from disk: set an unreadable file aside, or stop."""
        if not self._unreadable:
            return
        try:
            os.replace(path, path.with_suffix(".json.bad"))
        except FileNotFoundError:
            return
        except OSError:
            raise NsError(f"{path} can't be read, so ns won't overwrite it. Close whatever has it open "
                          "and try again.") from None
        print(f"ns: {path} couldn't be read; moved it to {path.with_suffix('.json.bad').name}", file=progress_stream())

    def save(self) -> None:
        path = self._path()
        with file_lock(path.with_suffix(".lock")):
            disk = State.load()
            disk._refuse_to_overwrite_unreadable(path)
            by_id = {job.id: job for job in disk.jobs}
            by_id.update({job.id: job for job in self.jobs})
            self.jobs = _cap_jobs(sorted(by_id.values(), key=lambda job: job.started))
            self.stopped = list(dict.fromkeys([*disk.stopped, *self.stopped]))[-MAX_STOPPED:]
            merged: dict[str, SessionRecord] = {record.id: record for record in disk.sessions}
            for record in self.sessions:
                other = merged.get(record.id)
                if other is not None:
                    # An unknown start (0) never beats a known one; the record with the earlier known start names the mode.
                    known = [r for r in (record, other) if r.started > 0]
                    first = min(known, key=lambda r: r.started) if known else record
                    record = SessionRecord(record.id, first.started, max(record.last_used, other.last_used), first.mode)
                merged[record.id] = record
            self.sessions = sorted((r for r in merged.values() if r.id not in self.stopped),
                                   key=lambda record: record.started)[-MAX_SESSIONS:]
            if self._session_changed:
                if self.session is None and self._forgot_current and disk.session \
                        and disk.session not in self.stopped:
                    # Another ns process made a different, live session current since we loaded.
                    self.session, self.session_used = disk.session, disk.session_used
                elif self.session in self.stopped:
                    self.session = None
            else:
                self.session, self.session_used = disk.session, disk.session_used
            self._session_changed = self._forgot_current = False
            atomic_write(path, json.dumps(self._payload(), indent=2) + "\n")

    def session_is_fresh(self, idle_timeout: int) -> bool:
        """True if the current session was used recently enough that its microVM is probably still up."""
        if not self.session:
            return False
        now = time.time()
        if now - self.session_used >= idle_timeout - 60:
            return False
        # A session ends after at most 8 hours however busy it is (same cap as sessions.probably_alive).
        started = next((r.started for r in self.sessions if r.id == self.session), 0.0)
        return not (started > 0 and now - started >= SESSION_MAX_SECONDS)

    def touch_session(self, session_id: str, mode: str = "run") -> None:
        """Make this the current session and record its use. mode only counts when the session is new."""
        now = time.time()
        self.session = session_id
        self.session_used = now
        self._session_changed = True
        self._forgot_current = False
        self.track_session(session_id, mode, now)

    def track_session(self, session_id: str, mode: str = "run", now: float | None = None) -> None:
        """Record a session ns started (or its use) without making it the current one."""
        now = time.time() if now is None else now
        for record in self.sessions:
            if record.id == session_id:
                record.last_used = now
                return
        self.sessions.append(SessionRecord(session_id, now, now, mode if mode in SESSION_MODES else "other"))

    def forget_session(self, session_id: str) -> None:
        """Record that a session was stopped so no other ns process brings it back."""
        if session_id not in self.stopped:
            self.stopped.append(session_id)
        self.sessions = [record for record in self.sessions if record.id != session_id]
        if self.session == session_id:
            self.session = None
            self._session_changed = self._forgot_current = True

    def add_job(self, record: JobRecord) -> None:
        self.jobs.append(record)

    def discard_job(self, job_id: str) -> None:
        """Forget a job that turned out not to exist, here and in the saved state."""
        self.jobs = [job for job in self.jobs if job.id != job_id]
        with file_lock(self._path().with_suffix(".lock")):
            disk = State.load()
            disk._refuse_to_overwrite_unreadable(self._path())
            if any(job.id == job_id for job in disk.jobs):
                disk.jobs = [job for job in disk.jobs if job.id != job_id]
                atomic_write(self._path(), json.dumps(disk._payload(), indent=2) + "\n")

    def find_job(self, job_id: str | None, modes: tuple[str, ...] | None = None) -> JobRecord:
        everything = self.jobs
        candidates = [job for job in everything if modes is None or job.mode in modes]
        if job_id is not None and not job_id.strip():
            raise NsError("The job ID is empty. Leave it out to use the latest job.")
        if not candidates and not (job_id and everything):
            raise NsError("No jobs started from this machine yet.")
        if job_id is None:
            return candidates[-1]
        matches = [job for job in candidates if job.id == job_id]
        if not matches:
            matches = [job for job in candidates if job.id.endswith(job_id)]
        if len(matches) > 1:
            ids = ", ".join(job.id[-8:] for job in matches[-5:])
            raise NsError(f"{job_id!r} matches more than one job ({ids}). Use more characters.")
        if not matches:
            other = [job for job in everything if job.id == job_id or job.id.endswith(job_id)]
            if modes and other:
                allowed = "/".join(modes)
                raise NsError(f"Job {job_id!r} is a `ns {other[-1].mode}` job; this command only works "
                              f"on {allowed} jobs. Exec jobs can't be resumed; start a new `ns run`.")
            raise NsError(f"No job {job_id!r} started from this machine. `ns status` lists recent jobs.")
        return matches[0]