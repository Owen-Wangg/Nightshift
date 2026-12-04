"""Developer configuration and local state, kept in ~/.kiro-remote/."""

from __future__ import annotations

import json
import os
import secrets
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import MISSING, asdict, dataclass, field, fields
from pathlib import Path


class KrError(Exception):
    """An error with a message meant for the user (no traceback)."""


def progress_stream():
    """Where progress lines go: stderr, except on Windows where they go to stdout.

    Windows PowerShell 5.1 turns every native stderr line into a NativeCommandError record and
    marks the command as failed, even when kr exits 0. Real errors still go to stderr.
    KR_PROGRESS=stdout or KR_PROGRESS=stderr overrides the default.
    """
    choice = os.environ.get("KR_PROGRESS", "").lower()
    if choice not in ("stdout", "stderr"):
        choice = "stdout" if sys.platform == "win32" else "stderr"
    return sys.stdout if choice == "stdout" else sys.stderr


def config_dir() -> Path:
    return Path(os.environ.get("KR_CONFIG_DIR") or Path.home() / ".kiro-remote")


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

    @classmethod
    def load(cls) -> Config:
        path = config_dir() / "config.json"
        if not path.exists():
            raise KrError("kr isn't set up on this machine yet. Run `kr onboard` (see the README).")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise KrError(f"{path} is unreadable or corrupt. Delete it and run `kr onboard` again.") from None
        if not isinstance(data, dict):
            raise KrError(f"{path} is corrupt. Delete it and run `kr onboard` again.")
        known = {f.name for f in fields(cls)}
        missing = [f.name for f in fields(cls) if f.default is MISSING and f.name not in data]
        if missing:
            raise KrError(f"{path} is missing {', '.join(missing)}. Delete it and run `kr onboard` again.")
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> Path:
        path = config_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(asdict(self), indent=2) + "\n")
        return path


def atomic_write(path: Path, text: str) -> None:
    """Write text to path so a reader never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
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
        path.unlink(missing_ok=True)


@contextmanager
def file_lock(path: Path, timeout: float = 10.0, stale: float = 30.0) -> Iterator[None]:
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
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > stale:
                    seen = _lock_token(path)  # left behind by a crashed process
                    if seen is not None and time.time() - path.stat().st_mtime > stale:
                        _unlink_if_token(path, seen)
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise KrError(f"Another kr command is holding {path}. Try again in a moment.") from None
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


MAX_JOBS = 100


@dataclass
class State:
    """Which session is current and which jobs this machine started.

    Several kr processes can run at once, so save() merges with what is on disk
    under a lock instead of overwriting it.
    """

    session: str | None = None
    session_used: float = 0.0
    jobs: list[JobRecord] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    _session_changed: bool = field(default=False, repr=False, compare=False)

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
                text = path.read_text(encoding="utf-8")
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
            return cls()  # unreadable right now; not proven damaged, so leave the file where it is
        try:
            data = json.loads(text)
            data.get("jobs")  # raises AttributeError unless this is a JSON object
        except (ValueError, AttributeError):
            # Only a cache of recent jobs; set the damaged file aside and start fresh.
            try:
                os.replace(path, path.with_suffix(".json.bad"))
            except OSError:
                pass
            return cls()
        known = {f.name for f in fields(JobRecord)}
        jobs = []
        for job in data.get("jobs") or []:
            if isinstance(job, dict) and known <= job.keys():
                jobs.append(JobRecord(**{k: job[k] for k in known}))
        return cls(
            session=data.get("session"),
            session_used=used if isinstance(used := data.get("session_used"), (int, float)) else 0.0,
            jobs=jobs,
            stopped=[s for s in data.get("stopped") or [] if isinstance(s, str)],
        )

    def save(self) -> None:
        path = self._path()
        with file_lock(path.with_suffix(".lock")):
            disk = State.load()
            by_id = {job.id: job for job in disk.jobs}
            by_id.update({job.id: job for job in self.jobs})
            self.jobs = sorted(by_id.values(), key=lambda job: job.started)[-MAX_JOBS:]
            self.stopped = list(dict.fromkeys([*disk.stopped, *self.stopped]))[-20:]
            if self._session_changed:
                if self.session in self.stopped:
                    self.session = None
            else:
                self.session, self.session_used = disk.session, disk.session_used
            self._session_changed = False
            data = {"session": self.session, "session_used": self.session_used,
                    "jobs": [asdict(job) for job in self.jobs], "stopped": self.stopped}
            atomic_write(path, json.dumps(data, indent=2) + "\n")

    def session_is_fresh(self, idle_timeout: int) -> bool:
        """True if the current session was used recently enough that its microVM is probably still up."""
        return bool(self.session) and time.time() - self.session_used < idle_timeout - 60

    def touch_session(self, session_id: str) -> None:
        self.session = session_id
        self.session_used = time.time()
        self._session_changed = True

    def forget_session(self, session_id: str) -> None:
        """Record that a session was stopped so no other kr process brings it back."""
        if session_id not in self.stopped:
            self.stopped.append(session_id)
        if self.session == session_id:
            self.session = None
            self._session_changed = True

    def add_job(self, record: JobRecord) -> None:
        self.jobs.append(record)

    def discard_job(self, job_id: str) -> None:
        """Forget a job that turned out not to exist, here and in the saved state."""
        self.jobs = [job for job in self.jobs if job.id != job_id]
        with file_lock(self._path().with_suffix(".lock")):
            disk = State.load()
            if any(job.id == job_id for job in disk.jobs):
                disk.jobs = [job for job in disk.jobs if job.id != job_id]
                data = {"session": disk.session, "session_used": disk.session_used,
                        "jobs": [asdict(job) for job in disk.jobs], "stopped": disk.stopped}
                atomic_write(self._path(), json.dumps(data, indent=2) + "\n")

    def find_job(self, job_id: str | None, modes: tuple[str, ...] | None = None) -> JobRecord:
        everything = self.jobs
        candidates = [job for job in everything if modes is None or job.mode in modes]
        if job_id is not None and not job_id.strip():
            raise KrError("The job ID is empty. Leave it out to use the latest job.")
        if not candidates and not (job_id and everything):
            raise KrError("No jobs started from this machine yet.")
        if job_id is None:
            return candidates[-1]
        matches = [job for job in candidates if job.id == job_id]
        if not matches:
            matches = [job for job in candidates if job.id.endswith(job_id)]
        if len(matches) > 1:
            ids = ", ".join(job.id[-8:] for job in matches[-5:])
            raise KrError(f"{job_id!r} matches more than one job ({ids}). Use more characters.")
        if not matches:
            other = [job for job in everything if job.id == job_id or job.id.endswith(job_id)]
            if modes and other:
                allowed = "/".join(modes)
                raise KrError(f"Job {job_id!r} is a `kr {other[-1].mode}` job; this command only works "
                              f"on {allowed} jobs. Exec jobs can't be resumed; start a new `kr run`.")
            raise KrError(f"No job {job_id!r} started from this machine. `kr status` lists recent jobs.")
        return matches[0]