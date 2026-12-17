"""ns wait: block until jobs end, reading the S3 objects `ns status` reads (no microVM is started)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError, ReadTimeoutError
from botocore.exceptions import ConnectionError as BotoConnectionError

from .aws import (
    HEARTBEAT_STALE_SECONDS,
    job_prefix,
    login_hint,
    parallel_map,
    read_beat,
    read_exit_code,
)
from .config import STOPPED_EXIT, NsError, strip_urls
from .output import say

POLL_SECONDS = 1  # steady wait between checks
FIRST_POLL_SECONDS = 0.25  # waits during the first FAST_POLL_WINDOW seconds
FAST_POLL_WINDOW = 10  # seconds of waiting at FIRST_POLL_SECONDS before the steady pace
REPORT_TAIL_LINES = 20  # default for --tail
TIMEOUT_EXIT = 124  # like timeout(1), so a script can tell "still running" from "failed"
SETTLE_CAP_SECONDS = 10  # a missing output-final.log (new runtime only) is retried until the exit code is this old
MAX_READ_FAILURES = 5  # S3 reads that fail in a row before ns gives up ...
READ_FAILURE_TICK = 3  # a failure counts once per this many seconds, so MAX_READ_FAILURES keeps its 12 to 15 s
SESSION_ASK_SECONDS = 20  # a session's job states are asked again after this long (the first back-off step)
SESSION_ASK_BACKOFF = (20, 60, 180)  # seconds between asks of one session: the longer it says nothing new, the rarer
YOUNG_JOB_SECONDS = 5  # a job this young has no heartbeat to read yet: its heartbeat is not asked for
REPORT_WORKERS = 16  # parallel log reads for --report
OUTPUT_FINAL_MAX_BYTES = 8 * 1024 * 1024  # kiro-remote keeps only this much of a longer log (see put_output_final_live)
NEW_RUNTIME_MARKERS = ("result-live", "spec-live")  # objects only a runtime that writes output-final.log promptly has


def poll_wait(elapsed: float) -> float:
    """Seconds to sleep after `elapsed` seconds of waiting: FIRST_POLL_SECONDS for the first window, then POLL_SECONDS."""
    return FIRST_POLL_SECONDS if elapsed < FAST_POLL_WINDOW else POLL_SECONDS


def job_age(job_id: str, now: float) -> float | None:
    """Seconds since the job's id timestamp (`j20260101-000000-xxxxxx`, UTC), or None when the id has none."""
    match = re.fullmatch(r"j(\d{8}-\d{6})-[0-9a-f]{6}", job_id)
    if not match:
        return None
    try:
        started = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return now - started.timestamp()


def job_state(s3, bucket: str, prefix: str, now: float, age: float | None = None) -> str:
    """"finished:N", "running", "stale" (no exit code, old heartbeat: stopped, or the S3 copy is behind) or
    "stopped" (no exit code, and the last heartbeat is older than FAN_DEAD_SECONDS, the limit `ns fan` uses)."""
    from .commands import FAN_DEAD_SECONDS, _s3_get, _s3_text

    # The exit code and the heartbeat are read in the same round: a running job costs one round trip, not two.
    # A job younger than YOUNG_JOB_SECONDS (`age`) has no heartbeat yet: only its exit code is read.
    reads = [lambda: read_exit_code(lambda key: _s3_get(s3, bucket, key), prefix)[0]]
    if age is None or age >= YOUNG_JOB_SECONDS:
        reads.append(lambda: read_beat(lambda key: _s3_text(s3, bucket, key), prefix))
    code_r, *beat_rs = parallel_map(lambda read: read(), reads)
    if isinstance(code_r, BaseException):
        raise code_r
    if code_r:
        return f"finished:{code_r}"
    if not beat_rs:
        return "running"
    beat_r = beat_rs[0]
    if isinstance(beat_r, BaseException):
        raise beat_r
    beat = beat_r
    if beat is None:
        text, modified = _s3_get(s3, bucket, prefix + "heartbeat")
        beat = int(modified) if text and modified else 0
    if not beat:
        return "running"  # nothing synced yet: a job that just started
    if now - beat < HEARTBEAT_STALE_SECONDS:
        return "running"
    return "stopped" if now - beat > FAN_DEAD_SECONDS else "stale"


def _ask_session(ctx, session: str) -> dict[str, str]:
    from .commands import session_job_states

    try:
        return session_job_states(ctx.remote(session))
    except Exception:  # noqa: BLE001 - no way to ask: keep waiting
        return {}


def session_ended(ctx, job_id: str, states: dict[str, dict[str, str]], *, now: float | None = None,
                  asked_at: dict[str, float] | None = None, pending: dict | None = None,
                  asks: dict[str, int] | None = None) -> bool:
    """True if ns knows the job's session is stopped or past its 8 hour life (asking it would only start an empty
    microVM), or the live session itself reports the job "stopped". A session that can't be reached, or doesn't
    list the job, proves nothing: the heartbeat limit decides. `states` caches each session's answer; with
    `asked_at` (session -> time) an answer older than SESSION_ASK_SECONDS is asked again. With `pending` (session ->
    Future) the ask runs on a daemon thread, so a session that must first boot (about 25 s, billed) never stalls
    the caller: the answer is False until it arrives. `asks` counts the answers per session: the next ask comes
    20, then 60, then 180 s after the last answer (SESSION_ASK_BACKOFF)."""
    state = ctx.state
    job = next((j for j in getattr(state, "jobs", []) if j.id == job_id), None)
    session = getattr(job, "session", None)
    if not session:
        return False
    if session in getattr(state, "stopped", []):
        return True
    if now is not None and hasattr(state, "sessions"):
        from .sessions import within_lifetime

        if not within_lifetime(state, session, now):
            return True
    if pending is not None and now is not None:
        asks = {} if asks is None else asks
        future = pending.get(session)
        if future is not None and future.done():
            del pending[session]
            states[session] = future.result()
            asks[session] = asks.get(session, 0) + 1
            if asked_at is not None:
                asked_at[session] = now
        if session not in pending:
            steps = SESSION_ASK_BACKOFF
            step = steps[min(max(asks.get(session, 1) - 1, 0), len(steps) - 1)]
            if session not in states or (asked_at is not None and now - asked_at.get(session, now) >= step):
                from .aws import start_daemon

                pending[session] = start_daemon(lambda: _ask_session(ctx, session))
        return states.get(session, {}).get(job_id) == "stopped"
    if asked_at is not None and now is not None and now - asked_at.get(session, now) >= SESSION_ASK_SECONDS:
        states.pop(session, None)
    if session not in states:
        states[session] = _ask_session(ctx, session)
        if asked_at is not None and now is not None:
            asked_at[session] = now
    return states[session].get(job_id) == "stopped"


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
             all_running: bool = False, *, report: bool = False, tail: int = REPORT_TAIL_LINES, sleep=time.sleep, clock=None) -> int:
    """Wait for the jobs. Exit codes: 0 when every job that ended exited 0 (with --any: the first to end did),
    1 when a job failed, 125 when none failed but a job was stopped (its session ended before it finished),
    124 on timeout, 130 on Ctrl+C, 2 on an error (expired login, S3 unreadable). Jobs are never cancelled."""
    wall = clock or time.time  # compared with S3 times (epoch seconds)
    # Durations (timeout, pace, failure ticks) use a clock that never steps back; a test's own clock is used as is.
    clock = time.monotonic if clock is None else clock
    if timeout_min is not None and timeout_min <= 0:
        raise NsError("--timeout must be more than 0 minutes.")
    if not refs and not all_running:
        raise NsError("Name at least one job (its last 4 characters, as in `ns logs`) or use --all-running.")
    ids = [ctx.state.find_job(ref).id for ref in refs]
    s3, bucket = ctx.s3(), ctx.cfg.bucket
    if all_running:
        from .commands import _jobs_from_s3

        rows = _jobs_from_s3(ctx)
        if rows is None:
            raise NsError("Couldn't read the job list from S3, so --all-running can't tell which jobs run. "
                          "Name the jobs instead.")
        ids += [row["id"] for row in rows if row["state"] == "running" and row["id"] not in ids]
        if not ids:
            say("No running jobs.")
            return 0
    ids = list(dict.fromkeys(ids))
    deadline = None if timeout_min is None else clock() + timeout_min * 60
    states = dict.fromkeys(ids, "running")
    say(f"Waiting for {len(ids)} job(s); checking every {FIRST_POLL_SECONDS:g} s at first, then every {POLL_SECONDS} s. Ctrl+C stops waiting, not the jobs.")
    failures = 0
    last_counted = None
    started = clock()
    asked: dict[str, dict[str, str]] = {}  # session -> its job states, kept across polls (SESSION_ASK_SECONDS)
    asked_at: dict[str, float] = {}
    ask_futures: dict = {}  # session -> Future of an ask running on a daemon thread
    asks: dict[str, int] = {}  # session -> answers received (the back-off step)
    reported: set[str] = set()
    first_seen: dict[str, float] = {}
    try:
        while True:
            try:
                now = wall()
                open_ids = [j for j in ids if not is_done(states[j])]
                found = parallel_map(
                    lambda j, now=now: job_state(s3, bucket, job_prefix(ctx.cfg.developer, j), now, job_age(j, now)),
                    open_ids,
                )
                for job_id, state in zip(open_ids, found):
                    if isinstance(state, Exception):
                        raise state
                    # A stale heartbeat alone proves nothing (the S3 copy lags): only a session that is gone,
                    # or a heartbeat older than FAN_DEAD_SECONDS (job_state), ends the wait.
                    if (state == "stale" or (state == "running" and job_id in known_stopped(ctx))) \
                            and session_ended(ctx, job_id, asked, now=now, asked_at=asked_at,
                                         pending=ask_futures, asks=asks):
                        state = "stopped"
                    states[job_id] = state
                failures, last_counted = 0, None
                if report:
                    _report_new(ctx, s3, bucket, ids, states, reported, tail, clock=wall, first_seen=first_seen)
            except (BotoCoreError, ClientError) as error:
                hint = login_hint(error, getattr(ctx.cfg, "profile", None))
                if hint and not isinstance(error, (BotoConnectionError, HTTPClientError, ReadTimeoutError)):
                    # An expired login or a missing profile cannot succeed on a retry: say so once, at once.
                    raise NsError(strip_urls(hint) + " The jobs keep running.") from error
                if last_counted is None or clock() - last_counted >= READ_FAILURE_TICK:
                    failures += 1
                    last_counted = clock()
                if failures >= MAX_READ_FAILURES:
                    _print(ids, states)
                    raise NsError(f"Couldn't read job state from S3 {failures} times in a row "
                                  f"({strip_urls(str(error))}). The jobs keep running; try again.") from error
            finished = [is_done(states[j]) for j in ids]
            pending = report and any(is_done(states[j]) and j not in reported for j in ids)
            if not pending and (any(finished) if any_job else all(finished)):
                break
            if deadline is not None and clock() >= deadline:
                _print(ids, states)
                say(f"Timed out after {timeout_min:g} min. The jobs keep running.")
                return TIMEOUT_EXIT
            sleep(poll_wait(clock() - started))
    except KeyboardInterrupt:
        say("\nStopped waiting. The jobs keep running.")
        return 130
    _print(ids, states)
    _print_hints(ctx, ids, states)
    ended = [states[j] for j in ids if is_done(states[j])]
    if all(succeeded(s) for s in ended):
        return 0
    return STOPPED_EXIT if all(s == "stopped" or succeeded(s) for s in ended) else 1


_PUSH_TARGET = re.compile(r"->\s*(?:refs/heads/)?(\S+)\s*$")
# Not inside a path: the VM workspace /home/agent/work/... must not read as a branch named agent/work/...
_AGENT_BRANCH = re.compile(r"(?<![\w/.~-])agent/[A-Za-z0-9._/-]*[A-Za-z0-9_]")


def log_branch(lines: list[str]) -> str:
    """The branch the job pushed, read from its log: the last `git push` result line (`... -> branch`) under a
    `To <url>` header (`From <url>` fetch blocks are ignored), else the last `agent/...` name mentioned.
    "-" when none."""
    pushed = []
    in_push = False
    for line in lines:
        if line.startswith("To "):
            in_push = True
        elif line.startswith("From "):
            in_push = False
        elif in_push:
            hit = _PUSH_TARGET.search(line)
            if hit and "HEAD" not in hit.group(1) and ("[new branch]" in line or ".." in line or "[" in line
                                                        or line.strip().startswith("*")):
                pushed.append(hit.group(1))
    if pushed:
        return pushed[-1]
    for line in reversed(lines):
        found = _AGENT_BRANCH.findall(line)
        if found:
            return found[-1]
    return "-"


_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_log_lines(text: str) -> list[str]:
    """The log's lines without terminal escape sequences or control characters (a job log is untrusted text);
    split on "\n" only, so a form feed or U+2028 doesn't cut a line in two."""
    text = _ANSI.sub("", text.replace("\r\n", "\n"))
    return [_CONTROL.sub("", line) for line in text.split("\n")]


_NOISE = ("[ns]", "[tool]")


def _plain(line: str) -> str:
    """The line stripped, or "" when it is a ns or tool line (never a summary)."""
    text = line.strip()
    return "" if text.startswith(_NOISE) else text


def log_summary(lines: list[str]) -> str:
    """The agent's own summary line, never a `[ns]` or `[tool]` line: the first line after a "Summary" heading, else
    the line before the last `[claude] result`, else the first agent line (the first non-empty line that is not
    `[ns]` or `[tool]`). "-" when the log has none."""
    for i, line in enumerate(lines):
        if "summary" in line.lower() and len(line.strip()) < 40 and not line.strip().startswith(_NOISE):
            rest = next((_plain(x) for x in lines[i + 1:] if _plain(x)), "")
            if rest:
                return rest[:200]
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip().startswith("[claude] result"):
            before = next((_plain(x) for x in reversed(lines[:i]) if _plain(x) and not _plain(x).startswith("[claude]")), "")
            if before:
                return before[:200]
            break
    return next((_plain(x)[:200] for x in lines if _plain(x)), "-")


def _read_report(s3, bucket: str, prefix: str, finished: bool, stopped: bool):
    """Everything one job's report needs, read in one go: (found, note, failed, modified, new_runtime).
    found is (text, capped) of output-final.log (for a stopped job without one: the tail of output.log)."""
    from .commands import _s3_get

    note, failed, modified, new_runtime, found = "output-final.log not found", False, None, False, None
    try:
        raw = _final_log(s3, bucket, prefix)
        found = (raw[0], raw[1] is not None and raw[1] > OUTPUT_FINAL_MAX_BYTES) if raw else None
    except (BotoCoreError, ClientError) as error:
        return None, strip_urls(str(error)), True, None, False
    if found is None and finished:
        try:
            modified = _s3_get(s3, bucket, prefix + "exit_code-live")[1] or _s3_get(s3, bucket, prefix + "exit_code")[1]
            new_runtime = any(_s3_get(s3, bucket, prefix + name)[0] is not None for name in NEW_RUNTIME_MARKERS)
        except (BotoCoreError, ClientError):
            modified = None
        if not new_runtime:  # an older image: its output-final.log comes a minute late, so show the live log's tail
            found, note = _output_tail(s3, bucket, prefix, note)
    elif found is None and stopped:
        found, note = _output_tail(s3, bucket, prefix, note)
    return found, note, failed, modified, new_runtime


def _output_tail(s3, bucket: str, prefix: str, note: str):
    """((text, False), "") from output.log, or (None, note) when it is missing or unreadable."""
    from .commands import _s3_get

    try:
        text = _s3_get(s3, bucket, prefix + "output.log")[0]
    except (BotoCoreError, ClientError):
        text = None
    return ((text, False), "") if text else (None, note)


def _final_log(s3, bucket: str, prefix: str):
    """commands._final_log, looked up at call time (tests and the CLI patch it there)."""
    from . import commands

    return commands._final_log(s3, bucket, prefix)


def _report_new(ctx, s3, bucket: str, ids: list[str], states: dict[str, str], reported: set[str], tail: int,
                *, clock=time.time, first_seen: dict[str, float] | None = None) -> None:
    """Print the report of every job that has just ended, once, in the order of `ids`: id, exit code, branch,
    summary, log tail. The logs are read in parallel. A finished job whose output-final.log is missing is
    reported at once, unless the runtime is one that writes it promptly (result-live or spec-live exists) and the
    exit code is under SETTLE_CAP_SECONDS old: then the log is still syncing and the next poll asks again.
    A log whose size says it was cut at OUTPUT_FINAL_MAX_BYTES is final: it never grows. A stopped job without
    output-final.log shows the tail of output.log."""
    first_seen = first_seen if first_seen is not None else {}
    todo = [j for j in ids if j not in reported and is_done(states[j])]
    reads = parallel_map(
        lambda j: _read_report(s3, bucket, job_prefix(ctx.cfg.developer, j), states[j].startswith("finished:"),
                               states[j] == "stopped"),
        todo, workers=REPORT_WORKERS)
    for job_id, read in zip(todo, reads):
        if isinstance(read, BaseException):
            if not isinstance(read, Exception):
                raise read
            read = (None, strip_urls(str(read)), True, None, False)
        found, note, failed, modified, new_runtime = read
        state = states[job_id]
        finished = state.startswith("finished:")
        code = state.split(":", 1)[1] if finished else "stopped"
        if finished and not failed and found is None and new_runtime:
            now = clock()
            seen = first_seen.setdefault(job_id, now)
            if now - (modified or seen) < SETTLE_CAP_SECONDS and now - seen < SETTLE_CAP_SECONDS:
                continue  # not reported yet: try again on the next poll
        if finished and not failed and found is None and new_runtime:  # the settle time is over: show what there is
            found, note = _output_tail(s3, bucket, job_prefix(ctx.cfg.developer, job_id), note)
        reported.add(job_id)
        lines = clean_log_lines(found[0]) if found else []
        if lines and not lines[-1]:
            lines.pop()  # the text's final newline
        print(f"== {job_id}  exit {code}  branch {log_branch(lines)}")
        print(f"   summary: {log_summary(lines) if lines else '(' + note + ')'}")
        print(f"   cost: {_cost_text(s3, bucket, job_prefix(ctx.cfg.developer, job_id))}")
        for line in lines[-tail:] if tail > 0 else []:
            print(f"   | {line}")


def _cost_text(s3, bucket: str, prefix: str) -> str:
    """The job's cost for a report line: `~$0.42`, or `-` when unknown (Kiro, or no result line)."""
    from .commands import cost_text, read_job_result

    try:
        return cost_text(read_job_result(s3, bucket, prefix))
    except Exception:  # noqa: BLE001 - a courtesy line: never changes the report
        return "-"


def _print(ids: list[str], states: dict[str, str]) -> None:
    for job_id in ids:
        print(_row(job_id, states[job_id]))


def _print_hints(ctx, ids: list[str], states: dict[str, str]) -> None:
    """For each waited job that ended with an error, one line when its engine stopped it: how to continue on the other."""
    from .commands import engine_unavailable, print_handoff_hint

    for job_id in ids:
        if states[job_id].startswith("finished:") and not succeeded(states[job_id]):
            record = engine_unavailable(ctx, job_id)
            if record:
                print_handoff_hint(job_id, record, ctx.cfg)
