"""Sessions ns started: `ns sessions` and `ns stop --all`.

ns only knows what it recorded in state.json. A session started by another machine, or one that
ns lost track of, is not listed; AWS is not asked, so "probably alive" is an estimate from the idle time.
"""

from __future__ import annotations

import contextlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError, ParamValidationError

from .config import SESSION_MAX_SECONDS, NsError, SessionRecord, State, valid_session_id
from .output import say

if TYPE_CHECKING:
    from .commands import Context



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


def probably_alive(record: SessionRecord, idle_timeout: int, now: float, busy: bool = False) -> bool:
    """Same rule as State.session_is_fresh, plus the 8 hour session limit. busy: the session runs a job ns
    recorded that has no exit code yet. Such a session stays up through the runtime's health check however
    long ns has not touched it, so only the 8 hour limit applies."""
    if record.last_used <= 0 or record.started <= 0:
        return False
    if busy:
        return now - record.started < SESSION_MAX_SECONDS
    return now - record.last_used < idle_timeout - 60 and now - record.started < SESSION_MAX_SECONDS


def session_started(state: State, session_id: str) -> float | None:
    """When ns first saw this session: its record, or else the oldest job recorded on it. None: no evidence."""
    times = [record.started for record in state.sessions if record.id == session_id and record.started > 0]
    times += [job.started for job in state.jobs if job.session == session_id and job.started > 0]
    return min(times) if times else None


def within_lifetime(state: State, session_id: str, now: float) -> bool:
    """True if the session may still be up: it started less than 8 hours ago, however long since ns used it.

    A session running a job stays up through the runtime's health check, so ns's own idle time says nothing
    about it. Only the 8 hour cap ends it for sure. With no evidence at all, it counts as ended.
    """
    if session_id in state.stopped:
        return False  # ns stopped it; touching it again would only start a new, empty microVM
    started = session_started(state, session_id)
    return started is not None and now - started < SESSION_MAX_SECONDS


def session_ended(state: State, session_id: str, idle_timeout: int, now: float) -> bool:
    """True when ns knows the session is gone: stopped by ns, or past the 8 hour cap. Touching it would
    only start a new, empty (billed) microVM."""
    if session_id in state.stopped:
        return True
    if session_id == state.session and state.session_is_fresh(idle_timeout):
        return False
    started = session_started(state, session_id)
    return started is not None and now - started >= SESSION_MAX_SECONDS


def describe(records: list[SessionRecord], current: str | None, idle_timeout: int, now: float,
             pooled: frozenset[str] = frozenset(), busy: frozenset[str] = frozenset()) -> list[str]:
    """Table lines, newest use first. Warm pool sessions (ns pool) show "pool" as their mode."""
    lines = [f"{'':1} {'SESSION':<40} {'MODE':<5} {'AGE':>6} {'IDLE':>6}  STATE"]
    for record in sorted(records, key=lambda r: r.last_used, reverse=True):
        known = record.started > 0 and record.last_used > 0
        age = duration(now - record.started) if known else "?"
        idle = duration(now - record.last_used) if known else "?"
        state = "probably alive" if probably_alive(record, idle_timeout, now, record.id in busy) else "probably ended"
        lines.append(f"{'*' if record.id == current else '':1} {record.id:<40} {'pool' if record.id in pooled else record.mode:<5} {age:>6} {idle:>6}  {state}")
    return lines


def session_rows(records: list[SessionRecord], current: str | None, idle_timeout: int, now: float,
                 busy: frozenset[str] = frozenset()) -> list[dict]:
    """Structured form of the table, newest use first. Seconds are null when ns has no timestamps."""
    rows = []
    for record in sorted(records, key=lambda r: r.last_used, reverse=True):
        known = record.started > 0 and record.last_used > 0
        rows.append({
            "id": record.id,
            "mode": record.mode,
            "current": record.id == current,
            "started": record.started if record.started > 0 else None,
            "last_used": record.last_used if record.last_used > 0 else None,
            "age_seconds": int(now - record.started) if known else None,
            "idle_seconds": int(now - record.last_used) if known else None,
            "probably_alive": probably_alive(record, idle_timeout, now, record.id in busy),
        })
    return rows


def _refuse_unreadable(state: State) -> None:
    """An unreadable state file is not an empty one: live sessions may be running."""
    if state._unreadable:
        raise NsError("ns can't read its state file right now, so it doesn't know which sessions are running. "
                      "Close whatever has state.json open and try again.")


def cmd_sessions(ctx: Context, as_json: bool = False) -> int:
    state = State.load()
    _refuse_unreadable(state)
    from .pool import busy_sessions, pool_ids

    busy = busy_sessions(ctx, state, ctx.cfg.idle_timeout, time.time())
    if as_json:
        rows = session_rows(state.sessions, state.session, ctx.cfg.idle_timeout, time.time(), busy)
        print(json.dumps(rows, indent=2), flush=True)
        return 0
    if not state.sessions:
        print("No sessions tracked by ns.")
        return 0
    print("\n".join(describe(state.sessions, state.session, ctx.cfg.idle_timeout, time.time(),
                          frozenset(pool_ids()), busy)))
    print()
    print(f"Idle timeout: {duration(ctx.cfg.idle_timeout)}. \"probably alive\" means used less than that ago (or running a job) and "
          "started under 8 hours ago; ns can't ask AWS. * is the current session.")
    print("End one with: ns stop --session SESSION_ID. End all of them: ns stop --all")
    return 0


def rejected_session_id(error: Exception, session_id: str) -> bool:
    """True if AWS refused to stop this session because its id is malformed (a parameter-validation error).

    Both conditions are needed: a validation error alone, or a malformed id with a network error, says
    nothing certain, so the session stays listed.
    """
    validation = isinstance(error, ParamValidationError) or (
        isinstance(error, ClientError) and error.response.get("Error", {}).get("Code") == "ValidationException")
    return validation and not valid_session_id(session_id)


def stop_all(ctx: Context) -> int:
    """Stop every tracked session. One line each; a failure doesn't end the loop. Non-zero if any failed."""
    state = State.load()
    _refuse_unreadable(state)
    targets = [record.id for record in state.sessions if record.id not in state.stopped]
    if not targets:
        say("No tracked sessions to stop.")
        return 0
    failed = 0
    remotes = {session_id: ctx.remote(session_id) for session_id in targets}

    def stop_one(session_id: str):
        try:
            return remotes[session_id].stop(), None
        except Exception as error:  # noqa: BLE001 - report it and go on with the next session
            return None, error

    with ThreadPoolExecutor(max_workers=min(len(targets), 8)) as pool:
        outcomes = list(pool.map(stop_one, targets))  # results come back in target order
    for session_id, (stopped, error) in zip(targets, outcomes, strict=True):
        label = f"...{session_id[-6:]}"
        if error is not None:
            if rejected_session_id(error, session_id):
                say(f"{label}: not a valid session ID (AWS rejected it: {error}); removed it from local state")
                state.forget_session(session_id)
                try:
                    state.save()
                except Exception as save_error:  # noqa: BLE001 - the id is unusable either way
                    failed += 1
                    say(f"{label}: couldn't update the local state: {save_error}")
                continue
            failed += 1
            say(f"{label}: FAILED to stop: {error}")
            continue
        say(f"{label}: stopped" if stopped else f"{label}: had already ended")
        state.forget_session(session_id)
        try:
            state.save()
        except Exception as error:  # noqa: BLE001 - the session is stopped; only the local record is stale
            say(f"{label}: stopped, but couldn't update the local state: {error}")
    from .pool import forget, pool_ids

    with contextlib.suppress(Exception):  # only pool.json is stale
        forget([s for s in pool_ids() if s in state.stopped])
    if failed:
        say(f"{failed} of {len(targets)} sessions could not be stopped; they stay in `ns sessions`. "
            "They end at the idle timeout. Run ns stop --all again to retry.")
        return 1
    say("Job logs and pushed branches are kept; workspaces on those sessions' disks are gone.")
    return 0
