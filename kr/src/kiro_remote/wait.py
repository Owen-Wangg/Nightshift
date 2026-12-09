"""kr wait: block until jobs end, reading the S3 objects `kr status` reads (no microVM is started)."""

from __future__ import annotations

import time

from botocore.exceptions import BotoCoreError, ClientError

from .aws import HEARTBEAT_STALE_SECONDS, job_prefix, parallel_map, poll_delay, read_beat, read_exit_code
from .config import KrError
from .output import say
from .sessions import probably_alive

POLL_SECONDS = 12  # longest wait between checks; the first ones are shorter (poll_delay)
STALE_GRACE_FACTOR = 3  # a job stale for this many stale thresholds counts as ended
TIMEOUT_EXIT = 124  # like timeout(1), so a script can tell "still running" from "failed"
MAX_READ_FAILURES = 5  # S3 reads that fail in a row before kr gives up


def job_state(s3, bucket: str, prefix: str, now: float) -> str:
    """"finished:N", "running", "stale" (no exit code, old heartbeat: stopped, or the S3 copy is behind) or
    "stopped" (no exit code, and the last heartbeat is older than 3x the stale threshold). Same rules as `kr status`."""
    from .commands import _s3_get, _s3_text

    code = read_exit_code(lambda key: _s3_get(s3, bucket, key), prefix)[0]
    if code:
        return f"finished:{code}"
    beat = read_beat(lambda key: _s3_text(s3, bucket, key), prefix)
    if beat is None:
        text, modified = _s3_get(s3, bucket, prefix + "heartbeat")
        beat = int(modified) if text and modified else 0
    if not beat:
        return "running"  # nothing synced yet: a job that just started
    if now - beat < HEARTBEAT_STALE_SECONDS:
        return "running"
    return "stopped" if now - beat > STALE_GRACE_FACTOR * HEARTBEAT_STALE_SECONDS else "stale"


def session_ended(ctx, job_id: str, now: float) -> bool:
    """True if kr knows the job's session is stopped, or (with the heartbeat stale) is no longer probably alive."""
    state = ctx.state
    job = next((j for j in getattr(state, "jobs", []) if j.id == job_id), None)
    session = getattr(job, "session", None)
    if not session:
        return False
    if session in getattr(state, "stopped", []):
        return True
    record = next((r for r in getattr(state, "sessions", []) if r.id == session), None)
    return record is not None and not probably_alive(record, ctx.cfg.idle_timeout, now)


def known_stopped(ctx) -> set[str]:
    stopped = set(getattr(ctx.state, "stopped", []))
    return {j.id for j in getattr(ctx.state, "jobs", []) if getattr(j, "session", None) in stopped}


def is_done(state: str) -> bool:
    return state.startswith("finished:") or state == "stopped"


def succeeded(state: str) -> bool:
    return state in ("finished:0",)


def _row(job_id: str, state: str) -> str:
    return f"{job_id[-4:]}  {job_id:<40}  {state}"


def cmd_wait(ctx, refs: list[str], timeout_min: float | None = None, any_job: bool = False,
             all_running: bool = False, *, sleep=time.sleep, clock=time.time) -> int:
    """Wait for the jobs. 0 when every job that ended exited 0 (with --any: the first to end did), 1 otherwise
    (a failed or stopped job), 124 on timeout, 130 on Ctrl+C. Jobs are never cancelled."""
    if timeout_min is not None and timeout_min <= 0:
        raise KrError("--timeout must be more than 0 minutes.")
    if not refs and not all_running:
        raise KrError("Name at least one job (its last 4 characters, as in `kr logs`) or use --all-running.")
    ids = [ctx.state.find_job(ref).id for ref in refs]
    s3, bucket = ctx.s3(), ctx.cfg.bucket
    if all_running:
        from .commands import _jobs_from_s3

        rows = _jobs_from_s3(ctx)
        if rows is None:
            raise KrError("Couldn't read the job list from S3, so --all-running can't tell which jobs run. "
                          "Name the jobs instead.")
        ids += [row["id"] for row in rows if row["state"] == "running" and row["id"] not in ids]
        if not ids:
            say("No running jobs.")
            return 0
    ids = list(dict.fromkeys(ids))
    deadline = None if timeout_min is None else clock() + timeout_min * 60
    states = dict.fromkeys(ids, "running")
    say(f"Waiting for {len(ids)} job(s); checking every 3 to {POLL_SECONDS} s. Ctrl+C stops waiting, not the jobs.")
    failures = 0
    polls = 0
    try:
        while True:
            try:
                now = clock()
                open_ids = [j for j in ids if not is_done(states[j])]
                found = parallel_map(
                    lambda j, now=now: job_state(s3, bucket, job_prefix(ctx.cfg.developer, j), now),
                    open_ids,
                )
                for job_id, state in zip(open_ids, found):
                    if isinstance(state, Exception):
                        raise state
                    # A running job keeps its session up past kr's idle time, so only a stale heartbeat
                    # plus an ended session proves the job is gone; a stopped session always does.
                    if (state == "stale" or (state == "running" and job_id in known_stopped(ctx))) \
                            and session_ended(ctx, job_id, now):
                        state = "stopped"
                    states[job_id] = state
                failures = 0
            except (BotoCoreError, ClientError) as error:
                failures += 1
                if failures >= MAX_READ_FAILURES:
                    _print(ids, states)
                    raise KrError(f"Couldn't read job state from S3 {failures} times in a row ({error}). "
                                  "The jobs keep running; try again.") from error
            finished = [is_done(states[j]) for j in ids]
            if (any(finished) if any_job else all(finished)):
                break
            if deadline is not None and clock() >= deadline:
                _print(ids, states)
                say(f"Timed out after {timeout_min:g} min. The jobs keep running.")
                return TIMEOUT_EXIT
            sleep(poll_delay(polls, POLL_SECONDS))
            polls += 1
    except KeyboardInterrupt:
        say("\nStopped waiting. The jobs keep running.")
        return 130
    _print(ids, states)
    ended = [states[j] for j in ids if is_done(states[j])]
    return 0 if all(succeeded(s) for s in ended) else 1


def _print(ids: list[str], states: dict[str, str]) -> None:
    for job_id in ids:
        print(_row(job_id, states[job_id]))
