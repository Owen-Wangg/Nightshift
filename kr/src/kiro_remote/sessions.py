"""Sessions kr started: `kr sessions` and `kr stop --all`.

kr only knows what it recorded in state.json. A session started by another machine, or one that
kr lost track of, is not listed; AWS is not asked, so "probably alive" is an estimate from the idle time.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from .config import SESSION_MAX_SECONDS, KrError, SessionRecord, State, progress_stream

if TYPE_CHECKING:
    from .commands import Context



def say(message: str = "") -> None:
    print(message, file=progress_stream(), flush=True)


def duration(seconds: float) -> str:
    """Compact age: 45s, 12m, 3h05m, 2d."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{max(seconds, 0)}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 48 * 3600:
        return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
    return f"{seconds // 86400}d"


def probably_alive(record: SessionRecord, idle_timeout: int, now: float) -> bool:
    """Same rule as State.session_is_fresh, plus the 8 hour session limit."""
    if record.last_used <= 0 or record.started <= 0:
        return False
    return now - record.last_used < idle_timeout - 60 and now - record.started < SESSION_MAX_SECONDS


def session_started(state: State, session_id: str) -> float | None:
    """When kr first saw this session: its record, or else the oldest job recorded on it. None: no evidence."""
    times = [record.started for record in state.sessions if record.id == session_id and record.started > 0]
    times += [job.started for job in state.jobs if job.session == session_id and job.started > 0]
    return min(times) if times else None


def within_lifetime(state: State, session_id: str, now: float) -> bool:
    """True if the session may still be up: it started less than 8 hours ago, however long since kr used it.

    A session running a job stays up through the runtime's health check, so kr's own idle time says nothing
    about it. Only the 8 hour cap ends it for sure. With no evidence at all, it counts as ended.
    """
    if session_id in state.stopped:
        return False  # kr stopped it; touching it again would only start a new, empty microVM
    started = session_started(state, session_id)
    return started is not None and now - started < SESSION_MAX_SECONDS


def session_ended(state: State, session_id: str, idle_timeout: int, now: float) -> bool:
    """True when kr knows the session is gone: stopped by kr, or past the 8 hour cap. Touching it would
    only start a new, empty (billed) microVM."""
    if session_id in state.stopped:
        return True
    if session_id == state.session and state.session_is_fresh(idle_timeout):
        return False
    started = session_started(state, session_id)
    return started is not None and now - started >= SESSION_MAX_SECONDS


def describe(records: list[SessionRecord], current: str | None, idle_timeout: int, now: float) -> list[str]:
    """Table lines, newest use first."""
    lines = [f"{'':1} {'SESSION':<40} {'MODE':<5} {'AGE':>6} {'IDLE':>6}  STATE"]
    for record in sorted(records, key=lambda r: r.last_used, reverse=True):
        known = record.started > 0 and record.last_used > 0
        age = duration(now - record.started) if known else "?"
        idle = duration(now - record.last_used) if known else "?"
        state = "probably alive" if probably_alive(record, idle_timeout, now) else "probably ended"
        lines.append(f"{'*' if record.id == current else '':1} {record.id:<40} {record.mode:<5} {age:>6} {idle:>6}  {state}")
    return lines


def _refuse_unreadable(state: State) -> None:
    """An unreadable state file is not an empty one: live sessions may be running."""
    if state._unreadable:
        raise KrError("kr can't read its state file right now, so it doesn't know which sessions are running. "
                      "Close whatever has state.json open and try again.")


def cmd_sessions(ctx: Context) -> int:
    state = State.load()
    _refuse_unreadable(state)
    if not state.sessions:
        print("No sessions tracked by kr.")
        return 0
    print("\n".join(describe(state.sessions, state.session, ctx.cfg.idle_timeout, time.time())))
    print()
    print(f"Idle timeout: {duration(ctx.cfg.idle_timeout)}. \"probably alive\" means used less than that ago and "
          "started under 8 hours ago; kr can't ask AWS. * is the current session.")
    print("End one with: kr stop --session SESSION_ID. End all of them: kr stop --all")
    return 0


def stop_all(ctx: Context) -> int:
    """Stop every tracked session. One line each; a failure doesn't end the loop. Non-zero if any failed."""
    state = State.load()
    _refuse_unreadable(state)
    targets = [record.id for record in state.sessions if record.id not in state.stopped]
    if not targets:
        say("No tracked sessions to stop.")
        return 0
    failed = 0
    for session_id in targets:
        label = f"...{session_id[-6:]}"
        try:
            stopped = ctx.remote(session_id).stop()
        except Exception as error:  # noqa: BLE001 - report it and go on with the next session
            failed += 1
            say(f"{label}: FAILED to stop: {error}")
            continue
        say(f"{label}: stopped" if stopped else f"{label}: had already ended")
        state.forget_session(session_id)
        try:
            state.save()
        except Exception as error:  # noqa: BLE001 - the session is stopped; only the local record is stale
            say(f"{label}: stopped, but couldn't update the local state: {error}")
    if failed:
        say(f"{failed} of {len(targets)} sessions could not be stopped; they stay in `kr sessions`. "
            "They end at the idle timeout. Run kr stop --all again to retry.")
        return 1
    say("Job logs and pushed branches are kept; workspaces on those sessions' disks are gone.")
    return 0
