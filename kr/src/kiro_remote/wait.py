"""kr wait: block until jobs end, reading the S3 objects `kr status` reads (no microVM is started)."""

from __future__ import annotations

import re
import time

from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError, ReadTimeoutError
from botocore.exceptions import ConnectionError as BotoConnectionError

from .aws import (
    HEARTBEAT_STALE_SECONDS,
    job_prefix,
    login_hint,
    parallel_map,
    poll_delay,
    read_beat,
    read_exit_code,
)
from .config import STOPPED_EXIT, KrError, strip_urls
from .output import say

POLL_SECONDS = 3  # longest wait between checks; the first ones are shorter (poll_delay)
FIRST_POLL_SECONDS = 0.5  # first two waits: 0.5, 0.5, 1, 2, then 3 s
REPORT_TAIL_LINES = 20  # default for --tail
TIMEOUT_EXIT = 124  # like timeout(1), so a script can tell "still running" from "failed"
SETTLE_CAP_SECONDS = 60  # a missing or short output-final.log is retried until the exit code is this old
MAX_READ_FAILURES = 5  # S3 reads that fail in a row before kr gives up


def job_state(s3, bucket: str, prefix: str, now: float) -> str:
    """"finished:N", "running", "stale" (no exit code, old heartbeat: stopped, or the S3 copy is behind) or
    "stopped" (no exit code, and the last heartbeat is older than FAN_DEAD_SECONDS, the limit `kr fan` uses)."""
    from .commands import FAN_DEAD_SECONDS, _s3_get, _s3_text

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
    return "stopped" if now - beat > FAN_DEAD_SECONDS else "stale"


def session_ended(ctx, job_id: str, states: dict[str, dict[str, str]]) -> bool:
    """True if kr knows the job's session is stopped, or the live session itself reports the job "stopped".
    A session that can't be reached, or doesn't list the job, proves nothing: the heartbeat limit decides."""
    state = ctx.state
    job = next((j for j in getattr(state, "jobs", []) if j.id == job_id), None)
    session = getattr(job, "session", None)
    if not session:
        return False
    if session in getattr(state, "stopped", []):
        return True
    if session not in states:
        from .commands import session_job_states

        try:
            states[session] = session_job_states(ctx.remote(session))
        except Exception:  # noqa: BLE001 - no way to ask: keep waiting
            states[session] = {}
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
             all_running: bool = False, *, report: bool = False, tail: int = REPORT_TAIL_LINES, sleep=time.sleep, clock=time.time) -> int:
    """Wait for the jobs. Exit codes: 0 when every job that ended exited 0 (with --any: the first to end did),
    1 when a job failed, 125 when none failed but a job was stopped (its session ended before it finished),
    124 on timeout, 130 on Ctrl+C, 2 on an error (expired login, S3 unreadable). Jobs are never cancelled."""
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
    say(f"Waiting for {len(ids)} job(s); checking every {FIRST_POLL_SECONDS:g} to {POLL_SECONDS} s. Ctrl+C stops waiting, not the jobs.")
    failures = 0
    polls = 0
    reported: set[str] = set()
    first_seen: dict[str, float] = {}
    try:
        while True:
            try:
                now = clock()
                asked: dict[str, dict[str, str]] = {}  # session -> its job states, asked once per poll
                open_ids = [j for j in ids if not is_done(states[j])]
                found = parallel_map(
                    lambda j, now=now: job_state(s3, bucket, job_prefix(ctx.cfg.developer, j), now),
                    open_ids,
                )
                for job_id, state in zip(open_ids, found):
                    if isinstance(state, Exception):
                        raise state
                    # A stale heartbeat alone proves nothing (the S3 copy lags): only a session that is gone,
                    # or a heartbeat older than FAN_DEAD_SECONDS (job_state), ends the wait.
                    if (state == "stale" or (state == "running" and job_id in known_stopped(ctx))) \
                            and session_ended(ctx, job_id, asked):
                        state = "stopped"
                    states[job_id] = state
                failures = 0
                if report:
                    _report_new(ctx, s3, bucket, ids, states, reported, tail, clock=clock, first_seen=first_seen)
            except (BotoCoreError, ClientError) as error:
                hint = login_hint(error, getattr(ctx.cfg, "profile", None))
                if hint and not isinstance(error, (BotoConnectionError, HTTPClientError, ReadTimeoutError)):
                    # An expired login or a missing profile cannot succeed on a retry: say so once, at once.
                    raise KrError(strip_urls(hint) + " The jobs keep running.") from error
                failures += 1
                if failures >= MAX_READ_FAILURES:
                    _print(ids, states)
                    raise KrError(f"Couldn't read job state from S3 {failures} times in a row "
                                  f"({strip_urls(str(error))}). The jobs keep running; try again.") from error
            finished = [is_done(states[j]) for j in ids]
            pending = report and any(is_done(states[j]) and j not in reported for j in ids)
            if not pending and (any(finished) if any_job else all(finished)):
                break
            if deadline is not None and clock() >= deadline:
                _print(ids, states)
                say(f"Timed out after {timeout_min:g} min. The jobs keep running.")
                return TIMEOUT_EXIT
            sleep(poll_delay(polls, POLL_SECONDS, FIRST_POLL_SECONDS))
            polls += 1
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
_AGENT_BRANCH = re.compile(r"\bagent/[A-Za-z0-9._/-]*[A-Za-z0-9_]")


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


def log_summary(lines: list[str]) -> str:
    """The first summary line: the first non-empty line after a "Summary" heading, else the first non-empty line."""
    for i, line in enumerate(lines):
        if "summary" in line.lower() and len(line.strip()) < 40:
            rest = next((x.strip() for x in lines[i + 1:] if x.strip()), "")
            if rest:
                return rest[:200]
    return next((x.strip()[:200] for x in lines if x.strip()), "-")


def _report_new(ctx, s3, bucket: str, ids: list[str], states: dict[str, str], reported: set[str], tail: int,
                *, clock=time.time, first_seen: dict[str, float] | None = None) -> None:
    """Print the report of every job that has just ended, once: id, exit code, branch, summary, log tail.
    A finished job whose output-final.log is missing or shorter than the log-size says, and whose exit code is
    under SETTLE_CAP_SECONDS old, stays unreported: the log is still syncing, the next poll asks again."""
    from .commands import _final_log, _s3_get

    first_seen = first_seen if first_seen is not None else {}
    for job_id in ids:
        state = states[job_id]
        if job_id in reported or not is_done(state):
            continue
        finished = state.startswith("finished:")
        prefix = job_prefix(ctx.cfg.developer, job_id)
        code = state.split(":", 1)[1] if finished else "stopped"
        try:
            found = _final_log(s3, bucket, prefix)
        except (BotoCoreError, ClientError) as error:
            found, note, failed = None, strip_urls(str(error)), True
        else:
            note, failed = "output-final.log not found", False
        if finished and not failed and (found is None or found[1] is not None):
            now = clock()
            seen = first_seen.setdefault(job_id, now)
            try:
                modified = _s3_get(s3, bucket, prefix + "exit_code-live")[1] or _s3_get(s3, bucket, prefix + "exit_code")[1]
            except (BotoCoreError, ClientError):
                modified = None
            if now - (modified or seen) < SETTLE_CAP_SECONDS and now - seen < SETTLE_CAP_SECONDS:
                continue  # not reported yet: try again on the next poll
        reported.add(job_id)
        lines = clean_log_lines(found[0]) if found else []
        if lines and not lines[-1]:
            lines.pop()  # the text's final newline
        print(f"== {job_id}  exit {code}  branch {log_branch(lines)}")
        print(f"   summary: {log_summary(lines) if lines else '(' + note + ')'}")
        for line in lines[-tail:] if tail > 0 else []:
            print(f"   | {line}")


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
