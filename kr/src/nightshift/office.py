"""kr office: a read-only local web server that shows your jobs, read from the S3 copy of the job folders.

Standard library only. It binds 127.0.0.1, needs a random token, checks the Host header (DNS rebinding)
and never starts an AgentCore session: every byte comes from s3://<bucket>/agents/users/<developer>/jobs/.
"""

from __future__ import annotations

import calendar
import concurrent.futures
import email.utils
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, unquote, urlsplit

from botocore.exceptions import BotoCoreError, ClientError

from .aws import EXIT_CODE_LIVE_NAME, HEARTBEAT_STALE_SECONDS, job_prefix, login_hint, read_beat
from .commands import ROLES, _s3_text, say
from .config import KrError

MAX_JOBS = 30
MAX_JOBS_LIMIT = 100  # the most `kr office --limit` accepts: every job costs several S3 reads per poll
TAIL_BYTES = 16 * 1024
HEAD_BYTES = 8 * 1024  # the start of a long log, read once per job for a branch or link printed early
MAX_LOG_BYTES = 64 * 1024
LIVE_TAIL_NAME = "log-tail-live"  # put to S3 by kr-remote every 60 s while a job runs (the mount exports late)
LIVE_GRACE_SECONDS = 300  # after the exit code, the live tail still fills in for a log the mount has not exported
RESULT_NAME = "result.json"
RESULT_RETRY_SECONDS = 600  # a missing result.json is looked for until the job ended this long ago
RESULT_MAX_TRIES = 100  # only when the job's end time is unknown; otherwise the time limit above decides
RESULT_TEXT_CHARS = 300
BATCH_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,59}$")  # a spec's "batch" label (ns fan, ns flow)
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,59}$")
JOBS_CACHE_SECONDS = 5.0
HEALTH_CACHE_SECONDS = 60.0  # /api/health (the help desk)
PROFILE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
IDLE_CACHE_SECONDS = 20.0  # the same cache while no job runs: only a job started elsewhere can change the list
LIST_WINDOW_DAYS = 7  # between full listings only folders newer than this are listed (see OfficeData._list_ids)
FULL_LIST_SECONDS = 3600.0  # the whole history is listed again this often (it also catches an odd or deleted folder)
LIVE_RECHECK_SECONDS = 10.0  # the log view asks for log-tail-live at most this often; kr-remote puts it every 60 s
FAILURE_CACHE_SECONDS = 3.0  # a failed listing is not retried by every request of every tab
FINISHED_CACHE_SECONDS = 60.0
STALE_CACHE_AFTER_SECONDS = 600  # a job with no heartbeat for this long is not read again on every poll
LOG_SETTLE_SECONDS = 10.0  # the synced log can lag the exit_code object by a few seconds
FLOW_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")  # a spec's "flow" and "task" (ns flow); the same limits as its manifest
FLOW_STEPS = ("plan", "work", "fix", "test", "review", "integrate", "final-test")
JOB_ID = re.compile(r"^j\d{8}-\d{6}-[0-9a-f]{4,6}$")  # 6 hex digits since the client change; older ids have 4
STATIC_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")
UNSAFE_CHARS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
SUMMARY_CHARS = 120
PROMPT_CHARS = 4000  # full text for the details panel; the list view uses the first line
LAST_LINE_CHARS = 160
BLOCKED_MARK = "kr-guard BLOCKED"
TOOL_CHARS = 80  # the last tool call, for the hover card
DETAIL_CHARS = 200  # a blocked or error line kept for the panel
SUBAGENT_NAMES = 5
ERROR_LINE = re.compile(r"^(?:kr[\w-]*: )?(?:error|fatal)\b", re.IGNORECASE)
TEST_COUNT = re.compile(r"\b(\d{1,7}) (passed|failed|errors?)\b")
SOCKET_TIMEOUT_SECONDS = 15
HEADER_DEADLINE_SECONDS = 10  # all of the request line and headers must arrive within this time
REQUEST_QUEUE_SIZE = 16
MAX_REQUEST_THREADS = 32  # concurrent request threads; further connections wait, then are dropped
THREAD_WAIT_SECONDS = 5.0
SHOW_TOKEN_ENV = "KR_OFFICE_SHOW_TOKEN"  # "1": print and open a URL holding the token (the default is a one-time ticket URL)
DEBUG_ENV = "KR_OFFICE_DEBUG"  # "1": log method, path (no query), status and exception class of each request to stderr
STALE_LINK_PAGE = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Nightshift office</title></head>"
                   "<body><h1>Nightshift office</h1><p>This link is not valid any more. Run <code>ns office</code> again "
                   "and use the new link.</p></body></html>")
CSP = ("default-src 'none'; script-src {script}; style-src {style}; connect-src 'self'; "
       "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
STATIC_TYPES = {".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".json": "application/json",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}  # not the OS registry
INDEX_TOKEN = "__KR_TOKEN__"  # placeholders in index.html, filled in when the page is served
INDEX_NONCE = "__KR_NONCE__"
INDEX_MODULES = "<!-- __KR_MODULES__ -->"  # replaced by one script tag per office_static/m-*.js
MODULE_FILE = re.compile(r"m-[a-z0-9][a-z0-9-]*\.js")
MODULE_ORDER = re.compile(r"//\s*kr-order:\s*(\d{1,6})\s*")  # the first line of a module file; the default is DEFAULT_ORDER
DEFAULT_ORDER = 1000


# ------------------------------------------------------------------ reading S3


def _ranged(s3, bucket: str, key: str, byte_range: str, empty_total: int = 0) -> tuple[bytes, int, int]:
    """(bytes, start offset, object size) for a ranged GET. A missing or empty object gives (b"", 0, 0)."""
    try:
        reply = s3.get_object(Bucket=bucket, Key=key, Range=byte_range)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code in ("NoSuchKey", "404", "NotFound"):
            return b"", 0, 0
        if code == "InvalidRange":  # the start is at or past the end (or the object is empty)
            start = int(byte_range.removeprefix("bytes=").split("-")[0] or 0)
            if start > 0:  # the object may have shrunk or been replaced: report its real size
                total = _ranged(s3, bucket, key, "bytes=-1")[2]
                if total < start:
                    return b"", total, total
            return b"", start, empty_total or start
        raise
    data = reply["Body"].read()
    match = CONTENT_RANGE.fullmatch(reply.get("ContentRange") or "")
    if match:
        return data, int(match.group(1)), int(match.group(3))
    return data, 0, len(data)  # the whole object came back


def _exit_code_object(s3, bucket: str, key: str) -> tuple[str, float | None]:
    """(text, LastModified as epoch seconds or None) of the job's exit code; ("", None) when it is missing.

    key is the mount's exit_code object. The exit_code-live object kr-remote puts beside it is read first and
    wins; without it (older runtimes) the mount's file is used."""
    text, modified = _exit_code_one(s3, bucket, key.rsplit("/", 1)[0] + "/" + EXIT_CODE_LIVE_NAME)
    return (text, modified) if text else _exit_code_one(s3, bucket, key)


def _exit_code_one(s3, bucket: str, key: str) -> tuple[str, float | None]:
    try:
        reply = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return "", None
        raise
    modified = reply.get("LastModified")
    return reply["Body"].read().decode("utf-8", errors="replace").strip(), modified.timestamp() if modified else None


def read_live_tail(s3, bucket: str, key: str, cache: dict, recheck: float = 0.0, now: float = 0.0) -> tuple[bytes, int] | None:
    """(last bytes of the log, the log's full size) from the log-tail-live object, or None when there is none.

    kr-remote puts it every 60 s while a job runs, because the mounted output.log reaches S3 only after it has
    stopped changing. cache (one dict per job) keeps the last ETag and body, so an unchanged object costs a
    conditional request that answers 304. With recheck > 0 a cached answer less than that many seconds old (by
    the caller's clock, now) is returned without any request. The tail is optional: any failure gives None."""
    if recheck and "data" in cache and 0 <= now - cache.get("checked", -1e9) < recheck:
        return cache["data"], cache["size"]
    request = {"Bucket": bucket, "Key": key}
    if cache.get("etag"):
        request["IfNoneMatch"] = cache["etag"]
    try:
        reply = s3.get_object(**request)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code in ("304", "NotModified") and "data" in cache:
            cache["checked"] = now
            return cache["data"], cache["size"]
        if code in ("NoSuchKey", "404", "NotFound"):
            cache.clear()
        return None
    except BotoCoreError:
        return None
    data = reply["Body"].read()
    try:
        size = int((reply.get("Metadata") or {}).get("log-size", ""))
    except ValueError:
        size = len(data)
    size = max(size, len(data))
    cache.update(etag=reply.get("ETag"), data=data, size=size, checked=now)
    return data, size


def _dot_segments(path: str) -> bool:
    """True when a path holds a "." or ".." segment, also percent-encoded: a browser would resolve it."""
    return any(unquote(part).strip() in (".", "..") or "%2e" in part.lower() for part in path.split("/"))


def _branch_name(value) -> str | None:
    if not isinstance(value, str) or not BRANCH_PATTERN.fullmatch(value):
        return None
    return None if _dot_segments(value) or ".." in value or "//" in value else value


def clean_text(text: str) -> str:
    """text with bidi, zero-width and control characters (not newline or tab) shown as escapes such as u202e."""
    return UNSAFE_CHARS.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10**9 else 0


def _epoch(value) -> int | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None  # json.loads accepts Infinity, -Infinity, NaN and 1e400
    return int(value) if value > 0 else None


def _result_counts(raw) -> dict | None:
    """The whole-log counters kr-remote put in result.json ({"tools", "subagents", "blocked", "guard", "truncated"}),
    cleaned, or None for an older runtime that wrote none."""
    if not isinstance(raw, dict):
        return None
    guard = []
    for entry in raw.get("guard") if isinstance(raw.get("guard"), list) else []:
        if isinstance(entry, dict) and len(guard) < 10:
            guard.append({"msg": clean_text(str(entry.get("msg") or "")[:DETAIL_CHARS]),
                          "hint": clean_text(str(entry.get("hint") or "")[:DETAIL_CHARS]), "count": _count(entry.get("count"))})
    return {"tools": _count(raw.get("tools")), "subagents": _count(raw.get("subagents")), "blocked": _count(raw.get("blocked")),
            "guard": guard, "truncated": raw.get("truncated") is True}


def _usage(raw) -> dict | None:
    """The cost numbers kr-remote put in result.json, as numbers only: {"cost_usd", "cost_source", "turns", "duration_ms"}
    or None when there is no usable cost, turns or duration (never a made-up 0)."""
    if not isinstance(raw, dict):
        return None

    def number(value, integer=False):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return None
        return int(value) if integer else round(float(value), 6)
    usage = {"cost_usd": number(raw.get("cost_usd")), "turns": number(raw.get("turns"), True),
             "duration_ms": number(raw.get("duration_ms"), True)}
    if all(v is None for v in usage.values()):
        return None
    usage["cost_source"] = "reported" if raw.get("cost_source") == "reported" and usage["cost_usd"] is not None else "unknown"
    return usage


def read_result(s3, bucket: str, prefix: str, meta: dict, now: float) -> dict | None:
    """What became of a finished job's work, from the result.json kr-remote writes at the end of the job.

    {"status": clean, preserved, failed or skipped, "branch": the safety branch it pushed, "head_branch": the
    branch the workspace was on, "reason", "began_at", "ended_at", "diff": files, lines and commits it changed}, or None while there is no usable file.
    A file that was found is kept in meta; a missing one is looked for again only while the job is recent."""
    if meta.get("result") is not None or meta.get("result_gone"):
        return meta.get("result")
    meta["result_tries"] = tries = meta.get("result_tries", 0) + 1
    try:
        data = json.loads(_s3_text(s3, bucket, prefix + "result-live") or _s3_text(s3, bucket, prefix + RESULT_NAME) or "null")
    except ValueError:
        data = None
    if isinstance(data, dict):
        status = data.get("status")
        reason = clean_text(str(data.get("reason") or "")[:RESULT_TEXT_CHARS]) or None
        diff = data.get("diff")
        if isinstance(diff, dict):
            diff = {key: _count(diff.get(key)) for key in ("files", "added", "deleted", "commits")}
            diff["subject"] = str(data["diff"].get("subject") or "")[:120]
        else:
            diff = None
        meta["result"] = {"usage": _usage(data.get("usage")), "status": status if status in ("clean", "preserved", "failed", "skipped") else None,
                          "branch": _branch_name(data.get("branch")), "head_branch": _branch_name(data.get("head_branch")),
                          "reason": reason, "began_at": _epoch(data.get("began_at")), "ended_at": _epoch(data.get("ended_at")),
                          "diff": diff}
        stopped = data.get("engine_unavailable")
        if isinstance(stopped, dict) and isinstance(stopped.get("reason"), str):
            meta["result"]["engine_unavailable"] = {"reason": clean_text(stopped["reason"][:40]),
                                                    "message": clean_text(str(stopped.get("message") or "")[:RESULT_TEXT_CHARS])}
        counts = _result_counts(data.get("counts"))
        if counts:
            meta["result"]["counts"] = counts  # absent from results of older runtimes
        return meta["result"]
    exit_at = meta.get("exit_at")
    if exit_at is None:
        gone = tries >= RESULT_MAX_TRIES
    else:
        gone = now - exit_at > RESULT_RETRY_SECONDS
    if gone:
        meta["result_gone"] = True  # an older runtime wrote none, or the file never arrived
    return None


def _started_epoch(text: str) -> int | None:
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        return None


def _tail_lines(data: bytes, start: int) -> list[str]:
    """Non-empty lines of a log tail. The first line is dropped when the read began in the middle of the file.

    With start > 0, data's first byte is the one before the window: when it is a newline, the line after it
    is whole. Only "\n" separates lines, so odd characters such as U+2028 do not make fake lines."""
    if start > 0 and data[:1] == b"\n":
        text = data[1:].decode("utf-8", errors="replace")
    else:
        text = data.decode("utf-8", errors="replace")
        if start > 0:
            text = text.partition("\n")[2]
    lines = text.split("\n")
    return [line.rstrip() for line in lines if line.strip()]


def _test_summary(lines: list[str]) -> dict | None:
    """{"passed", "failed"} from the last pytest, jest or similar summary line ("2 failed, 41 passed in 3.2s"),
    or None. Errors count as failed."""
    for line in reversed(lines):
        found = TEST_COUNT.findall(line)
        if not found or not (" in " in line or "Tests:" in line or "=" in line):
            continue
        if not any(word in ("passed", "failed") for _, word in found) and not line.startswith("="):
            continue  # "Found 3 errors in 2 files" (mypy, tsc, ruff) is not a test run; only a pytest banner may say errors alone
        counts = {"passed": 0, "failed": 0}
        for number, word in found:
            counts["passed" if word == "passed" else "failed"] += int(number)
        return counts
    return None


def classify(lines: list[str]) -> dict:
    """activity-related fields from log lines: last_line, tools, subagents, blocked and the log-based activity,
    plus the details the panel shows: the last guard block, sub-agent names, the last error line, test counts."""
    tools = subagents = blocked = 0
    last_tool: str | None = None  # the last [tool] line that is not [tool] status
    any_tool = False
    blocked_last: str | None = None
    names: list[str] = []
    error_line: str | None = None
    for line in lines:
        if BLOCKED_MARK in line:
            blocked += 1
            blocked_last = line.split(BLOCKED_MARK, 1)[1].lstrip(": ").strip()[:DETAIL_CHARS] or BLOCKED_MARK
        elif line.startswith("[tool]"):
            any_tool = True
            if line.startswith("[tool] status"):
                continue
            last_tool = line
            if line.startswith("[tool] Sub-agent"):
                subagents += 1
                name = line.partition(":")[2].strip()[:80]
                if name and name not in names:
                    names.append(name)
            else:
                tools += 1
        elif ERROR_LINE.match(line):
            error_line = line[:DETAIL_CHARS]
    if any(BLOCKED_MARK in line for line in lines[-5:]):
        activity = "blocked"
    elif last_tool is not None and last_tool.startswith("[tool] Sub-agent"):
        activity = "subagent"
    elif any_tool:
        activity = "tool"
    else:
        activity = "thinking"
    names = [clean_text(n) for n in names]
    blocked_last = clean_text(blocked_last) if blocked_last else blocked_last
    error_line = clean_text(error_line) if error_line else error_line
    return {"activity": activity, "last_line": clean_text(lines[-1][:LAST_LINE_CHARS]) if lines else "",
            "tools": tools, "subagents": subagents, "blocked": blocked, "blocked_last": blocked_last,
            "last_tool": clean_text(last_tool[len("[tool]"):].strip()[:TOOL_CHARS]) or None if last_tool else None,
            "subagent_names": names[-SUBAGENT_NAMES:], "error_line": error_line, "tests": _test_summary(lines)}

# Role inference for jobs without a valid role in spec.json. First matching row wins; exec jobs are ops first.
ROLE_KEYWORDS: tuple[tuple[str, re.Pattern], ...] = tuple(
    (role, re.compile(pattern, re.IGNORECASE)) for role, pattern in (
        ("board", (r"\b(?:review(?:s|ed|er|ers|ing)?|judges?|judged|judging|councils?|audit(?:s|ed|ing|or|ors)?"
                  r"|critiques?|critiqued|critiquing)\b")),
        ("ceo", (r"\b(?:plan(?:s|ner|ners|ning)?|orchestrat(?:e|es|ed|ing|or|ors|ion)"
                r"|coordinat(?:e|es|ed|ing|or|ors|ion)|integrat(?:e|es|ed|ing|ion))\b")),
        ("qa", r"\b(?:smoke tests?|verif(?:y|ies|ied|ying|ication|ications)|qa|test suites?)\b"),
        ("research", (r"\b(?:research(?:es|ed|er|ers|ing)?|probes?|probed|probing"
                     r"|investigat(?:e|es|ed|ing|ion|ions|or)|assess(?:es|ed|ing|ment|ments)?"
                     r"|survey(?:s|ed|ing)?)\b")),
    ))
LINK_MAX_CHARS = 300
LINK_TRAILING = ")]>`*,.;\"'"
GITHUB_URL = re.compile(r"https://github\.com/[^\s\"'<>`)\]]+")
COMPARE_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:compare|pull/new)/\S+")
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
URL_SLUG = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)(?:/|$)")
FORK_SLUG = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
PUSHED_REF = re.compile(r"refs/heads/(agent/[A-Za-z0-9._/-]+)")
LINK_BRANCH = re.compile(r"/(?:compare/(?:[^\s?#]*\.\.\.)?|pull/new/)(agent/[A-Za-z0-9._/-]+)")


def infer_role(text: str, mode: str | None) -> str:
    """The role of a job with no role of its own, from its prompt or command text."""
    if mode == "exec":
        return "ops"
    for role, pattern in ROLE_KEYWORDS:
        if pattern.search(text):
            return role
    return "dev"


def _role(spec: dict) -> tuple[str, str]:
    """(role, role_source): source is "set" for a valid role in the spec, else "inferred"."""
    role = spec.get("role")
    if role == "judge":
        role = "board"
    if role in ROLES:
        return role, "set"
    return infer_role(str(spec.get("command") or spec.get("prompt") or ""), spec.get("mode")), "inferred"


def job_slugs(spec: dict) -> frozenset[str]:
    """Lower-cased owner/repo slugs a job's links may point to: its repository and its fork."""
    repo = spec.get("repo")
    if not isinstance(repo, dict):
        return frozenset()
    found = set()
    if isinstance(repo.get("slug"), str):
        found.add(repo["slug"].lower())
    fork = FORK_SLUG.match(repo["fork"]) if isinstance(repo.get("fork"), str) else None
    if fork:
        found.add(fork.group(1).lower())
    return frozenset(found)


def _github_urls(text: str, slugs=None) -> list[str]:
    """https://github.com URLs in text, trimmed of trailing punctuation and markdown, at most 300 characters.

    With slugs (lower-case owner/repo strings), only URLs of those repositories are kept; None keeps all."""
    urls = []
    for found in GITHUB_URL.findall(text):
        url = found.rstrip(LINK_TRAILING)
        if len(url) > LINK_MAX_CHARS:
            continue
        if _dot_segments(url.partition("?")[0].partition("#")[0].split("github.com", 1)[1]):
            continue  # "/../" would move the link to another repository when the browser opens it
        if slugs is not None:
            match = URL_SLUG.match(url)
            if not match or match.group(1).lower() not in slugs:
                continue
        urls.append(url)
    return urls


def parse_links(text: str, slugs=None) -> dict:
    """{"compare": last compare or pull/new URL or None, "pr": last pull/<number> URL or None}.

    slugs limits the links to those repositories (see _github_urls)."""
    urls = _github_urls(text, slugs)
    compare = [u for u in urls if COMPARE_URL.fullmatch(u)]
    pulls = [u for u in urls if PR_URL.fullmatch(u)]
    return {"compare": compare[-1] if compare else None, "pr": pulls[-1] if pulls else None}


def parse_branch(text: str, slugs=None) -> str | None:
    """The agent/* branch pushed: the last refs/heads/ match, else the last compare or pull/new link's branch.

    slugs limits the links to those repositories (see _github_urls)."""
    pushed = [m.rstrip("./") for m in PUSHED_REF.findall(text) if _branch_name(m.rstrip("./"))]
    if pushed:
        return pushed[-1]
    found = [m.group(1).rstrip("./") for url in _github_urls(text, slugs) if (m := LINK_BRANCH.search(url))
             and COMPARE_URL.fullmatch(url) and _branch_name(m.group(1).rstrip("./"))]
    return found[-1] if found else None


def read_meta(s3, bucket: str, prefix: str) -> dict:
    """The parts of a job that never change once written: its spec and started_at."""
    try:
        spec = json.loads(_s3_text(s3, bucket, prefix + "spec-live") or _s3_text(s3, bucket, prefix + "spec.json") or "{}")
    except ValueError:
        spec = {}
    return {"spec": spec if isinstance(spec, dict) else {},
            "started_at": (_s3_text(s3, bucket, prefix + "started_at") or "").strip()}


def _timed_text(s3, bucket: str, key: str, seen: dict) -> str | None:
    """Like _s3_text. For heartbeat-live it also notes S3's own clock in seen: the object's LastModified and the
    reply's Date header, so a beat's age does not depend on the viewer's clock."""
    try:
        reply = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return None
        raise
    if key.endswith("/heartbeat-live"):
        modified = reply.get("LastModified")
        date = ((reply.get("ResponseMetadata") or {}).get("HTTPHeaders") or {}).get("date")
        try:
            if hasattr(modified, "timestamp") and date:
                seen["modified"], seen["now"] = modified.timestamp(), email.utils.parsedate_to_datetime(date).timestamp()
        except (TypeError, ValueError):
            seen.clear()
    return reply["Body"].read().decode("utf-8", errors="replace")


def read_job(s3, bucket: str, prefix: str, now: float, meta: dict | None = None) -> dict:
    """One JOB object. meta, when given, is the result of read_meta from an earlier read.

    It also remembers a finished job's exit code and result in meta, so later reads skip those requests."""
    job_id = prefix.rstrip("/").rsplit("/", 1)[-1]
    meta = meta or read_meta(s3, bucket, prefix)
    spec = meta["spec"]
    code_text = meta.get("exit_code")
    if not code_text:
        code_text, meta["exit_at"] = _exit_code_object(s3, bucket, prefix + "exit_code")
    if code_text:
        meta["exit_code"] = code_text  # a job's exit code never changes
    exit_code: int | None = None
    beat = beat_age_s3 = None
    if code_text:
        state = "finished"
        try:
            exit_code = int(code_text)
        except ValueError:
            exit_code = None
    else:
        seen: dict = {}
        beat = read_beat(lambda key: _timed_text(s3, bucket, key, seen), prefix) or 0
        if beat and "now" in seen:  # S3's clock for both ends: a wrong clock on this machine changes nothing
            beat_age_s3, now = max(0, int(seen["now"] - seen["modified"])), seen["now"]
        else:
            beat_age_s3 = None
        state = "running" if (beat_age_s3 if beat_age_s3 is not None else now - beat) < HEARTBEAT_STALE_SECONDS else "stale"
        if beat:
            meta["beat"] = beat  # the last heartbeat seen, kept to date the end of the job later
    data, start, total = _ranged(s3, bucket, prefix + "output.log", f"bytes=-{TAIL_BYTES + 1}")
    exit_at = meta.get("exit_at")
    if state != "finished" or exit_at is None or now - exit_at < LIVE_GRACE_SECONDS:
        # the mounted log reaches S3 late: a longer live tail from kr-remote is the better source while it lasts
        live = read_live_tail(s3, bucket, prefix + LIVE_TAIL_NAME, meta.setdefault("live", {}))
        if live and live[1] > total:
            data = live[0][-(TAIL_BYTES + 1):]
            start, total = live[1] - len(data), live[1]
    else:
        meta.pop("live", None)  # the grace is over: the tail (up to 64 KB per job) is not read again
    tail = _tail_lines(data, start)
    info = classify(tail)
    text = "\n".join(tail)
    head = _head_text(s3, bucket, prefix, start, meta)
    if state == "finished":
        info["activity"] = "done" if exit_code == 0 else "failed"
    result = read_result(s3, bucket, prefix, meta, now) if state == "finished" else None
    counts = (result or {}).get("counts")
    if counts:  # whole-log numbers from kr-remote replace the ones from the log tail
        info.update(tools=counts["tools"], subagents=counts["subagents"], blocked=counts["blocked"])
    repo = spec.get("repo")
    slugs = job_slugs(spec)
    mode = spec.get("mode")
    role, role_source = _role(spec)
    full = str(spec.get("command") or spec.get("prompt") or "")
    branch = parse_branch(text, slugs) or (parse_branch(head, slugs) if head else None)
    if exit_code == 5:
        branch = None  # exit 5 is "not pushed": a branch in the log is a failed push or someone else's
    branch_source = "log" if branch else None
    links = _merge_links(parse_links(text, slugs), parse_links(head, slugs) if head else None)
    if result:
        # what kr-remote recorded wins over the log (which may quote a rejected push or another job's branch). A
        # preserved result pushed its safety branch; otherwise the branch the workspace was on, unless the save failed.
        recorded = None
        if result["status"] == "preserved" and result["branch"]:
            recorded = result["branch"]
        elif result["status"] != "failed" and (result["head_branch"] or "").startswith("agent/"):
            recorded = result["head_branch"]
        if recorded:
            branch = recorded
            branch_source = "result"
            fork = FORK_SLUG.match(repo["fork"]) if isinstance(repo, dict) and isinstance(repo.get("fork"), str) else None
            if fork and not links["compare"] and not links["pr"]:
                links["compare"] = f"https://github.com/{fork.group(1)}/compare/{branch}"
    started = _started_epoch(meta["started_at"])
    elapsed = beat_age = None
    elapsed_approx = False
    if state == "finished":
        ended = (result or {}).get("ended_at")
        if ended is None:  # no result.json: the last heartbeat seen is within a minute, the export time is later
            ended, elapsed_approx = meta.get("beat") or exit_at, True
        if started and ended and ended >= started:
            elapsed = int(ended - started)
    else:
        elapsed = max(0, int(now - started)) if started else None
        if state == "stale" and beat and started:  # the clock stops when the job was last seen alive
            elapsed, elapsed_approx = (max(0, int(beat - started)), True)
        beat_age = beat_age_s3 if beat_age_s3 is not None else (max(0, int(now - beat)) if beat else None)
    batch, model, base, resumed = spec.get("batch"), spec.get("model"), spec.get("base"), spec.get("resume_job")
    return {"id": job_id, "short": job_id[-4:], "role": role, "role_source": role_source, "mode": mode if mode in ("run", "resume", "exec")
            else "run", "repo": repo.get("slug") if isinstance(repo, dict) else None,
            "summary": clean_text(_cut(_first_line(full), SUMMARY_CHARS)), "prompt": clean_text(full[:PROMPT_CHARS]),
            "engine": None if mode == "exec" else ("claude" if spec.get("engine") == "claude" else "kiro"),
            "engine_unavailable": (result or {}).get("engine_unavailable"),
            "state": state, "exit_code": exit_code, "started_at": meta["started_at"], **info,
            "branch": branch, "branch_source": branch_source, "links": links, "result": result,
            "elapsed": elapsed, "elapsed_approx": elapsed_approx, "beat_age": beat_age,
            "batch": batch if isinstance(batch, str) and BATCH_PATTERN.fullmatch(batch) else None,
            "model": model if isinstance(model, str) and MODEL_PATTERN.fullmatch(model) else None, "base": _branch_name(base),
            "resume_of": resumed if isinstance(resumed, str) and JOB_ID.fullmatch(resumed) else None,
            **_flow_fields(spec)}


def _flow_fields(spec: dict) -> dict:
    """The optional flow structure ns flow writes into a spec; anything that does not fit is dropped (old jobs have none)."""
    flow, step, task, rnd, deps = (spec.get(k) for k in ("flow", "step", "task", "round", "depends_on"))
    ok = isinstance(flow, str) and FLOW_NAME.fullmatch(flow) and step in FLOW_STEPS
    return {"flow": flow if ok else None, "step": step if ok else None,
            "task": task if ok and isinstance(task, str) and FLOW_NAME.fullmatch(task) else None,
            "round": rnd if ok and isinstance(rnd, int) and not isinstance(rnd, bool) and 0 <= rnd <= 99 else 0,
            "depends_on": [d for d in deps[:20] if isinstance(d, str) and JOB_ID.fullmatch(d)] if ok and isinstance(deps, list) else []}


def _head_text(s3, bucket: str, prefix: str, tail_start: int, meta: dict) -> str:
    """The first HEAD_BYTES of a log whose tail read began later, else "". Read once and kept in meta.

    An empty answer (the mounted log is not in S3 yet while a live tail is used) is not kept, and is asked
    again at most once a minute."""
    if tail_start <= 0:
        return ""  # the tail already covers the whole log
    if "head" not in meta:
        if time.time() - meta.get("head_try", 0) < 60:
            return ""
        meta["head_try"] = time.time()
        data, _, _ = _ranged(s3, bucket, prefix + "output.log", f"bytes=0-{HEAD_BYTES - 1}")
        if not data:
            return ""
        meta["head"] = data.decode("utf-8", errors="replace")
    return meta["head"]

def _merge_links(tail: dict, head: dict | None) -> dict:
    """Links from the tail win (they are the latest); the head fills in what the tail does not show."""
    return {key: tail[key] or (head or {}).get(key) for key in tail}


def _cut(text: str, limit: int) -> str:
    """text, or its first limit-1 characters and an ellipsis when it is longer than limit."""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def _first_line(text: str) -> str:
    return next((ln.strip() for ln in text.splitlines() if ln.strip()), "")


class OfficeData:
    """Reads jobs and logs from S3. /api/jobs is cached for 5 s so several tabs share one read."""

    def __init__(self, s3, bucket: str, developer: str, clock=time.monotonic, max_jobs: int = MAX_JOBS,
                 profile: str | None = None):
        self.s3, self.bucket, self.developer, self.clock, self.max_jobs = s3, bucket, developer, clock, max_jobs
        self.profile = profile  # only to name it in the hint for an expired login
        self._lock = threading.Lock()
        self._cache: tuple[float, dict] | None = None
        self._meta: dict[str, dict] = {}  # job id -> spec and started_at, which never change
        self._finished: dict[str, tuple[float, dict]] = {}
        self._last: dict[str, dict] = {}  # job id -> the last job read without an error
        self._live: dict[str, dict] = {}  # job id -> the log-tail-live cache of the log view (see read_live_tail)
        self._failure: tuple[float, Exception] | None = None
        self._all_ids: set[str] = set()  # every job folder seen; see _list_ids
        self._all_at: float | None = None  # when the whole history was last listed
        self._idle = False  # the last result had no running job: the longer cache applies
        self._want = max_jobs  # how many jobs the next _load_jobs reads (set by jobs() under the lock)

    def jobs(self, limit: int | None = None, fresh: bool = False) -> dict:
        """limit raises the number of jobs for this call (the page's "load older jobs"); it never goes below
        max_jobs or above MAX_JOBS_LIMIT. The cache holds one result, so a different limit reads again. It lasts
        5 s, or 20 s while no job runs; fresh skips it when it is over 1 s old (the page's refresh key)."""
        limit = max(self.max_jobs, min(limit, MAX_JOBS_LIMIT)) if limit else self.max_jobs
        with self._lock:
            ttl = IDLE_CACHE_SECONDS if self._idle else JOBS_CACHE_SECONDS
            if fresh:
                ttl = 1.0
            if self._cache and self._cache[1].get("limit", limit) == limit and self.clock() - self._cache[0] < ttl:
                return self._cache[1]
            if self._failure and self.clock() - self._failure[0] < FAILURE_CACHE_SECONDS:
                raise self._failure[1]
            try:
                self._want = limit
                result = self._load_jobs()
            except Exception as error:
                self._failure = (self.clock(), error)
                raise
            self._failure = None
            self._idle = not any(job.get("state") == "running" for job in result["jobs"])
            self._cache = (self.clock(), result)
            return result

    @staticmethod
    def _long_stale(job: dict) -> bool:
        return job["state"] == "stale" and (job.get("beat_age") or 0) >= STALE_CACHE_AFTER_SECONDS

    def _keep_seconds(self, job: dict, job_id: str) -> float:
        """How long a cached job is reused: a stale one for a minute, a finished one for a minute and, once its
        log can no longer arrive late, until it leaves the list (a few more reads would only repeat the answer)."""
        exit_at = (self._meta.get(job_id) or {}).get("exit_at")
        if job["state"] == "finished" and exit_at and time.time() - exit_at > LIVE_GRACE_SECONDS:
            return float("inf")
        return FINISHED_CACHE_SECONDS

    def _list_ids(self, base: str) -> list[str]:
        """The job folder prefixes. Folders are never deleted, so listing them all costs one request per 1,000
        jobs ever run. The whole history is listed on the first call and then once an hour; in between only the
        folders from the last LIST_WINDOW_DAYS days are listed (job IDs start with a UTC date) and added to the
        ones known. A job whose ID is older than the window shows up at the next full listing."""
        tick = self.clock()
        kwargs = {}
        full = self._all_at is None or tick - self._all_at >= FULL_LIST_SECONDS
        if not full:
            since = time.strftime("%Y%m%d", time.gmtime(time.time() - LIST_WINDOW_DAYS * 86400))
            kwargs["StartAfter"] = f"{base}j{since}"
        found: set[str] = set()
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=base, Delimiter="/", **kwargs):
            found.update(entry["Prefix"] for entry in page.get("CommonPrefixes", []))
        # job IDs start with a UTC timestamp; other folders (such as latest/) must not take a place
        found = {p for p in found if JOB_ID.fullmatch(p.rstrip("/").rsplit("/", 1)[-1])}
        if full:
            self._all_ids, self._all_at = found, tick
        else:
            self._all_ids |= found
        return list(self._all_ids)

    def _load_jobs(self) -> dict:
        limit = self._want
        base = job_prefix(self.developer)
        ids = self._list_ids(base)
        newest = sorted(ids, reverse=True)[:limit]
        now, tick = time.time(), self.clock()

        def one(prefix: str) -> dict:
            job_id = prefix.rstrip("/").rsplit("/", 1)[-1]
            cached = self._finished.get(job_id)
            if cached and tick - cached[0] < self._keep_seconds(cached[1], job_id):
                if cached[1]["state"] == "stale":  # the page adds its own lateness to a beat age only since the poll
                    return {**cached[1], "beat_age": (cached[1]["beat_age"] or 0) + int(tick - cached[0])}
                return cached[1]
            try:
                meta = self._meta.get(job_id)
                if meta is None or not meta["spec"]:  # an empty spec may just not be synced yet: read it again
                    fresh = read_meta(self.s3, self.bucket, prefix)
                    if meta is None:
                        meta = self._meta[job_id] = fresh
                    else:
                        meta.update(spec=fresh["spec"], started_at=fresh["started_at"])  # keeps the head cache
                job = read_job(self.s3, self.bucket, prefix, now, meta)
            except Exception as error:  # noqa: BLE001 (one bad job must not hide the others)
                return {**(self._last.get(job_id) or _stub_job(job_id)), "error": _s3_message(error, self.profile)}
            self._last[job_id] = job
            exit_at = (self._meta.get(job_id) or meta).get("exit_at")
            settled = exit_at is None or time.time() - exit_at >= LOG_SETTLE_SECONDS  # the log may still be syncing
            done = self._meta.get(job_id) or meta
            late_result = job["state"] == "finished" and job["result"] is None and not done.get("result_gone")
            if settled and not late_result and (job["state"] == "finished" or self._long_stale(job)):
                self._finished[job_id] = (tick, job)
            return job

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(one, newest))
        keep = {prefix.rstrip("/").rsplit("/", 1)[-1] for prefix in newest}
        for job_id, live_cache in list(self._live.items()):  # the log view reads the live tail only within the grace
            exit_at = (self._meta.get(job_id) or {}).get("exit_at")
            if live_cache and exit_at and time.time() - exit_at >= LIVE_GRACE_SECONDS:
                self._live.pop(job_id, None)
        for table in (self._meta, self._finished, self._last, self._live):
            for stale in set(table) - keep:
                del table[stale]
        return {"generated_at": time.time(), "developer": self.developer, "jobs": jobs, "total": len(ids), "limit": limit}

    def log(self, job_id: str, offset: int) -> dict:
        prefix = job_prefix(self.developer, job_id)
        key = prefix + "output.log"
        # exit_code first: reading it after the log could report done while the job's last bytes arrived
        # between the two reads. The synced log can still lag the exit_code object, so a job counts as
        # done only once that object is LOG_SETTLE_SECONDS old.
        known = self._meta.get(job_id) or {}
        if known.get("exit_code"):  # the jobs poll already read it, and an exit code never changes
            code_text, exit_at = known["exit_code"], known.get("exit_at")
        else:
            code_text, exit_at = _exit_code_object(self.s3, self.bucket, prefix + "exit_code")
        finished = bool(code_text) and (exit_at is None or time.time() - exit_at >= LOG_SETTLE_SECONDS)
        byte_range = f"bytes=-{TAIL_BYTES}" if offset == -1 else f"bytes={offset}-{offset + MAX_LOG_BYTES - 1}"
        if offset == -1:
            data, start, total = _ranged(self.s3, self.bucket, key, byte_range)
            skip = 0
            while skip < min(len(data), 3) and data[skip] & 0xC0 == 0x80:  # started inside a UTF-8 character
                skip += 1
            data, start = data[skip:], start + skip
        else:
            data, start, total = _ranged(self.s3, self.bucket, key, byte_range, empty_total=offset)
        live = None
        if not code_text or exit_at is None or time.time() - exit_at < LIVE_GRACE_SECONDS:
            live = read_live_tail(self.s3, self.bucket, prefix + LIVE_TAIL_NAME, self._live.setdefault(job_id, {}),
                                  recheck=LIVE_RECHECK_SECONDS, now=self.clock())
        # The mounted log reaches S3 late. While the live tail (a longer, newer copy of the end) is ahead of it,
        # serve from the tail, so the offset never goes back to the old object's size (that would repeat text).
        if live and (live[1] > total if offset == -1 else (not data and live[1] >= offset)):
            tail, size = live
            tail_start = size - len(tail)
            if offset == -1:
                tail, begin = tail[-TAIL_BYTES:], size - min(len(tail), TAIL_BYTES)
                skip = 0
                while skip < min(len(tail), 3) and tail[skip] & 0xC0 == 0x80:
                    skip += 1
                data, start = tail[skip:], begin + skip
            elif offset >= tail_start:
                data, start = tail[offset - tail_start:offset - tail_start + MAX_LOG_BYTES], offset
            else:  # more than the tail's size was written since the last read: say so instead of hiding the gap
                data, start = tail[:MAX_LOG_BYTES], tail_start
            if start + len(data) < size:
                data = _complete_utf8(data)  # keep a split character for the next read
            text = data.decode("utf-8", errors="replace")
            if offset != -1 and offset < tail_start:
                text = "\n[... output skipped: the live copy of the log holds only its last part ...]\n" + text
            return {"text": text, "offset": start + len(data), "done": False, "live": True}
        if finished and start + len(data) >= total:
            # The mounted log can still lag a job that ended: the runtime puts the whole log to S3 as
            # output-final.log, so read that when it is longer than what the mount exported.
            final = _ranged(self.s3, self.bucket, prefix + "output-final.log", byte_range, empty_total=offset)
            if final[2] > total:
                data, start, total = final
                if offset == -1:
                    skip = 0
                    while skip < min(len(data), 3) and data[skip] & 0xC0 == 0x80:
                        skip += 1
                    data, start = data[skip:], start + skip
        end = start + len(data)
        at_end = end >= total
        if not (at_end and finished):
            data = _complete_utf8(data)  # keep a split character for the next read
        end = start + len(data)
        return {"text": data.decode("utf-8", errors="replace"), "offset": end,
                "done": finished and at_end and end >= total}

def _s3_message(error: Exception, profile: str | None = None) -> str:
    """One line for the page. An expired or missing AWS login gets the command that fixes it."""
    hint = login_hint(error, profile)
    if hint:
        return hint
    code = error.response.get("Error", {}).get("Code") if isinstance(error, ClientError) else None
    return f"Couldn't read from S3{f' ({code})' if code else ''}."


def _stub_job(job_id: str) -> dict:
    """A placeholder for a job that could not be read and has no earlier good read."""
    return {"id": job_id, "short": job_id[-4:], "role": "dev", "role_source": "inferred", "mode": "run", "repo": None,
            "summary": "", "state": "stale", "exit_code": None, "started_at": "", "activity": "thinking",
            "last_line": "", "last_tool": None, "tools": 0, "subagents": 0, "blocked": 0, "blocked_last": None, "subagent_names": [],
            "error_line": None, "tests": None, "branch": None, "branch_source": None,
            "links": {"compare": None, "pr": None}, "result": None, "elapsed": None, "elapsed_approx": False,
            "beat_age": None, "batch": None, "model": None, "base": None, "resume_of": None}


def _complete_utf8(data: bytes) -> bytes:
    """data without an incomplete UTF-8 sequence at its end."""
    for back in range(1, min(4, len(data)) + 1):
        byte = data[-back]
        if byte & 0xC0 == 0x80:
            continue
        if byte < 0xC2 or byte > 0xF4:  # ASCII or an invalid byte: a complete unit (invalid decodes to U+FFFD)
            return data
        need = 2 if byte >> 5 == 0b110 else 3 if byte >> 4 == 0b1110 else 4
        return data if back >= need else data[:-back]
    return data


# ------------------------------------------------------------------ HTTP


class Handler(BaseHTTPRequestHandler):
    server: OfficeServer
    server_version = "kr-office"
    protocol_version = "HTTP/1.1"
    timeout = SOCKET_TIMEOUT_SECONDS  # a client that stalls mid-request frees its thread

    def setup(self) -> None:
        super().setup()
        # one deadline for the request line and headers: the per-read timeout alone lets a slow drip hold a thread
        self._deadline = threading.Timer(HEADER_DEADLINE_SECONDS, self._expire)
        self._deadline.daemon = True
        self._deadline.start()

    def _expire(self) -> None:
        try:
            self.request.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def parse_request(self) -> bool:
        try:
            return super().parse_request()
        finally:
            self._deadline.cancel()  # the headers are in; a slow S3 read is not a slow client

    def finish(self) -> None:
        self._deadline.cancel()
        super().finish()

    def log_message(self, *args) -> None:  # request lines hold the token; keep the terminal quiet
        pass

    def _debug(self, error: BaseException | None = None) -> None:
        """KR_OFFICE_DEBUG=1: one stderr line per request. The query, the cookie and a ticket are never printed."""
        if os.environ.get(DEBUG_ENV) != "1":
            return
        path = urlsplit(self.path).path
        if path.startswith("/open/"):
            path = "/open/<ticket>"
        extra = f" {type(error).__name__}" if error is not None else ""
        print(f"nightshift office: {self.command} {path[:200]} {getattr(self, '_status', '-')}{extra}", file=sys.stderr, flush=True)

    def _send(self, status: int, body: bytes, content_type: str, no_store: bool = False, cookie: bool = False,
              script_src: str = "'none'", location: str | None = None, etag: str | None = None) -> None:
        self._status = int(status)
        self.send_response(status)
        if etag:
            self.send_header("ETag", etag)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP.format(script=script_src, style=script_src))
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), clipboard-read=()")
        if self.close_connection:
            self.send_header("Connection", "close")
        if no_store:
            self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", f"{self._cookie_name()}={self.server.token}; Path=/; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json", no_store=True)

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        return (self.headers.get("Host") or "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _cookie_name(self) -> str:
        return f"kr_office_{self.server.server_address[1]}"  # cookies ignore ports, so the name carries it

    def _cookie_token(self) -> str | None:
        """The token from the page cookie, which lets a reload work after the page removed it from the URL."""
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self._cookie_name():
                return value
        return None

    def _token_ok(self, supplied: str | None) -> bool:
        return supplied is not None and hmac.compare_digest(supplied.encode(), self.server.token.encode())

    def do_GET(self) -> None:
        if self.headers.get("Content-Length") or self.headers.get("Transfer-Encoding"):
            self.close_connection = True  # a GET body is never read; it must not become the next request
        failure = None
        try:
            self._route()
        except (BotoCoreError, ClientError) as error:
            failure = error
            self._error(HTTPStatus.BAD_GATEWAY, _s3_message(error, self.server.data.profile))
        except (BrokenPipeError, ConnectionResetError) as error:
            failure = error
        except Exception as error:  # noqa: BLE001 (a request must never print a traceback or kill the server)
            failure = error
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal error.")
        self._debug(failure)

    def _method_not_allowed(self) -> None:
        self.close_connection = True  # the request body is never read, so the connection can't be reused
        if not self._host_ok():
            self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
        else:
            self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Read-only: only GET is allowed.")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_TRACE = _method_not_allowed

    def _route(self) -> None:
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")  # a page of another origin, e.g. a local dev server
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        if path == "/":
            # a stale ?token= (an old bookmark) must not hide a valid cookie
            if not (self._token_ok((query.get("token") or [None])[0]) or self._token_ok(self._cookie_token())):
                return self._send(HTTPStatus.FORBIDDEN, STALE_LINK_PAGE.encode(), "text/html; charset=utf-8", no_store=True)
            return self._index()
        if path.startswith("/open/"):
            # one-time ticket: sets the cookie and redirects to a URL without any secret in it
            if not self.server.use_ticket(path[len("/open/"):]):
                return self._send(HTTPStatus.FORBIDDEN, STALE_LINK_PAGE.encode(), "text/html; charset=utf-8", no_store=True)
            return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", no_store=True, cookie=True, location="/")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if not STATIC_NAME.fullmatch(name) or not name.strip(".") or name.lower() == "index.html" \
                    or os.path.splitext(name)[1].lower() not in STATIC_TYPES:
                return self._error(HTTPStatus.NOT_FOUND, "Not found.")
            return self._static(name, no_store=True)  # the page and its scripts are small and must match the server
        if path.startswith("/api/"):
            if not self._token_ok(self.headers.get("X-Kr-Token")):
                return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
            if path == "/api/jobs":
                raw = (query.get("limit") or [""])[0]
                data = self.server.data.jobs(int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 4 else None,
                                             fresh=(query.get("refresh") or [""])[0] == "1")
                return self._jobs(data)
            if path == "/api/session":
                return self._json(HTTPStatus.OK, self.server.session_info())
            if path == "/api/health":
                return self._json(HTTPStatus.OK, self.server.health())
            match = re.fullmatch(r"/api/jobs/([^/]+)/log", path)
            if match:
                return self._log(match.group(1), query)
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def _jobs(self, data: dict) -> None:
        """The list, with an ETag: the same list answers 304 to If-None-Match. generated_at is left out of the
        tag. A prompt that only repeats the summary is not sent (the page falls back to the summary)."""
        slim = {**data, "jobs": [{k: v for k, v in job.items() if not (k == "prompt" and v == job.get("summary"))}
                                 for job in data["jobs"]]}
        body = json.dumps(slim).encode()
        tagged = {k: v for k, v in slim.items() if k != "generated_at"}
        etag = '"' + hashlib.sha256(json.dumps(tagged, sort_keys=True).encode()).hexdigest()[:32] + '"'
        if self.headers.get("If-None-Match") == etag:
            return self._send(HTTPStatus.NOT_MODIFIED, b"", "application/json", no_store=True, etag=etag)
        self._send(HTTPStatus.OK, body, "application/json", no_store=True, etag=etag)

    def _log(self, job_id: str, query: dict) -> None:
        if not JOB_ID.fullmatch(job_id):
            return self._error(HTTPStatus.BAD_REQUEST, "Bad job id.")
        raw = (query.get("offset") or ["0"])[0]
        digits = raw.removeprefix("-")
        if not (raw.isascii() and digits.isdigit() and len(digits) <= 18):  # int() also takes Unicode digits
            return self._error(HTTPStatus.BAD_REQUEST, "offset must be an integer.")
        offset = int(raw)
        if offset < -1:
            return self._error(HTTPStatus.BAD_REQUEST, "offset must be -1 or more.")
        payload = self.server.data.log(job_id, offset)
        if isinstance(payload.get("text"), str):
            payload["text"] = clean_text(payload["text"])
        self._json(HTTPStatus.OK, payload)

    def _index(self) -> None:
        """The page, with the token and a per-response script nonce filled in (so a cookie-only reload works)."""
        nonce = secrets.token_urlsafe(16)
        page = render_index(self.server.token, nonce)
        self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8", no_store=True, cookie=True,
                   script_src=f"'nonce-{nonce}'")

    def _static(self, name: str, no_store: bool = False, cookie: bool = False) -> None:
        folder = static_dir()
        target = folder.joinpath(name)
        if not target.is_file():
            return self._error(HTTPStatus.NOT_FOUND, "Not found.")
        kind = STATIC_TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        if kind.startswith("text/") or kind in ("application/javascript", "application/json"):
            kind += "; charset=utf-8"
        self._send(HTTPStatus.OK, target.read_bytes(), kind, no_store=no_store, cookie=cookie)


def static_dir():
    """The office_static folder (a Traversable; tests point this at a copy)."""
    return resources.files("nightshift").joinpath("office_static")


def module_files() -> list[str]:
    """The names of the office_static/m-*.js files in load order: by the number in a first-line `// kr-order: N`
    comment (1000 when there is none), then by file name, so the order is the same on every machine."""
    ranked = []
    for entry in static_dir().iterdir():
        if not entry.is_file() or not MODULE_FILE.fullmatch(entry.name):
            continue
        with entry.open("r", encoding="utf-8") as handle:
            found = MODULE_ORDER.fullmatch(handle.readline().strip())
        ranked.append((int(found.group(1)) if found else DEFAULT_ORDER, entry.name))
    return [name for _, name in sorted(ranked)]


def render_index(token: str, nonce: str) -> str:
    """index.html with the token, the nonce and one nonce-carrying script tag for every module file."""
    raw = static_dir().joinpath("index.html").read_text(encoding="utf-8")
    tags = "\n".join(f'<script nonce="{INDEX_NONCE}" src="/static/{name}"></script>' for name in module_files())
    return raw.replace(INDEX_MODULES, tags).replace(INDEX_TOKEN, token).replace(INDEX_NONCE, nonce)


TICKET_TTL_SECONDS = 600  # a /open/ ticket that nobody used in this time stops working


def _profile_name(profile: str | None) -> str:
    name = os.environ.get("AWS_PROFILE") or profile or "default"
    return name if PROFILE_NAME.fullmatch(name) else "NAME"


def _age_text(seconds: float) -> str:
    seconds = max(0, int(seconds))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if seconds >= size:
            return f"{seconds // size} {unit}"
    return f"{seconds} s"


IDLE_SESSION_SECONDS = 300  # a billed session with no job and this much idle time is worth a warning
SESSION_MAX_SECONDS = 8 * 3600  # a session ends after at most 8 hours


def health_report(data: OfficeData, sessions: dict, now: float | None = None) -> dict:
    """Each check is {id, label, status ok|warn|bad, detail, fix}; fix is a command to copy (never run), or null.
    Details are fixed sentences: no error text from AWS and no job text goes into them."""
    now = time.time() if now is None else now
    checks: list[dict] = []
    profile = _profile_name(data.profile)
    jobs: list[dict] | None = None
    try:
        jobs = data.jobs()["jobs"]
        checks.append({"id": "aws", "label": "AWS login", "status": "ok", "detail": "S3 reads work.", "fix": None})
    except Exception as error:  # noqa: BLE001 - any failure is a finding, not a failed request
        hint = (login_hint(error, data.profile) or "").lower()
        if any(word in hint for word in ("expired", "rejected", "missing", "not found")):
            checks.append({"id": "aws", "label": "AWS login", "status": "bad",
                           "problem": "AWS login expired", "detail": "The AWS login is expired or missing.", "fix": f"aws sso login --profile {profile}"})
        else:
            checks.append({"id": "aws", "label": "AWS login", "status": "warn",
                           "problem": "S3 cannot be read", "detail": "S3 could not be read. Run ns doctor.", "fix": "ns doctor"})
    rows = [row for row in (sessions.get("sessions") or []) if isinstance(row, dict) and row.get("probably_alive")]
    active = any(job.get("state") == "running" for job in jobs or [])
    idle = min((row["idle_seconds"] for row in rows if isinstance(row.get("idle_seconds"), (int, float))), default=None)
    oldest = max((row["age_seconds"] for row in rows if isinstance(row.get("age_seconds"), (int, float))), default=0)
    if rows and not active and (jobs is None or idle is None or idle >= IDLE_SESSION_SECONDS):
        # Billed and idle: the one session problem worth a chip. A session with jobs on it is doing its work.
        since = f", idle for {_age_text(idle)}" if idle is not None else ""
        detail = (f"{len(rows)} session(s) probably still up with no job running{since}. A running session is billed until it ends."
                  if jobs is not None else f"{len(rows)} session(s) probably still running. A running session costs money.")
        problem = "session billed, no jobs running" if jobs is not None else "session still running"
        checks.append({"id": "session", "label": "Session", "status": "warn", "problem": problem, "detail": detail, "fix": "ns stop"})
    elif rows and oldest >= SESSION_MAX_SECONDS - 3600:
        checks.append({"id": "session", "label": "Session", "status": "warn", "problem": "session ends soon (8 h limit)",
                       "detail": f"A session has been up {_age_text(oldest)} and ends at 8 h.", "fix": None})
    elif rows:
        checks.append({"id": "session", "label": "Session", "status": "ok",
                       "detail": "A session is running and is in use.", "fix": None})
    else:
        checks.append({"id": "session", "label": "Session", "status": "ok", "detail": "No session is running.", "fix": None})
    if jobs is None:
        checks.append({"id": "jobs", "label": "Job data", "status": "warn", "problem": "job data not known",
                       "detail": "Not known: S3 could not be read.", "fix": None})
    else:
        beats = [job.get("beat_age") for job in jobs if job.get("state") == "running" and isinstance(job.get("beat_age"), (int, float))]
        newest = max((_started_epoch(str(job.get("started_at") or "")) or 0 for job in jobs), default=0)
        if beats and max(beats) > HEARTBEAT_STALE_SECONDS:
            checks.append({"id": "jobs", "label": "Job data", "status": "warn",
                           "problem": "a job has stopped reporting",
                           "detail": f"A running job has sent no heartbeat for {_age_text(max(beats))}.", "fix": "ns doctor"})
        elif newest:
            checks.append({"id": "jobs", "label": "Job data", "status": "ok",
                           "detail": f"The newest job started {_age_text(now - newest)} ago.", "fix": None})
        else:
            checks.append({"id": "jobs", "label": "Job data", "status": "ok", "detail": "No jobs yet.", "fix": None})
    from . import __version__
    checks.append({"id": "version", "label": "Nightshift version", "status": "ok", "detail": f"ns {__version__}. Update when a new release is out.",
                   "fix": "ns upgrade"})
    order = {"ok": 0, "warn": 1, "bad": 2}
    overall = max((c["status"] for c in checks), key=order.__getitem__)
    return {"overall": overall, "checks": checks, "generated_at": now, "ttl": HEALTH_CACHE_SECONDS}


class OfficeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows SO_REUSEADDR lets another process share the port
    request_queue_size = REQUEST_QUEUE_SIZE

    def __init__(self, port: int, data: OfficeData, token: str, sessions=None):
        super().__init__(("127.0.0.1", port), Handler)
        self.data, self.token = data, token
        self._sessions = sessions  # a function giving the sessions kr recorded locally (no AWS call), or None
        self._slots = threading.BoundedSemaphore(MAX_REQUEST_THREADS)
        self._tickets: dict[str, float] = {}
        self.ticket_clock = time.monotonic
        self._ticket_lock = threading.Lock()
        self._health: tuple[float, dict] | None = None
        self._health_lock = threading.Lock()

    def session_info(self) -> dict:
        """The sessions kr recorded in state.json, for the idle-session hint. Never an error: no data is {}."""
        if self._sessions is None:
            return {"sessions": []}
        try:
            info = self._sessions()
        except Exception:  # noqa: BLE001 - a hint is not worth a failed request
            return {"sessions": []}
        return info if isinstance(info, dict) else {"sessions": []}

    def health(self) -> dict:
        """Cheap ns doctor style checks for the help desk (m-helpdesk.js), cached HEALTH_CACHE_SECONDS. It reuses
        the jobs cache and the local session list; it asks AWS for nothing new and returns no secret."""
        with self._health_lock:
            now = self.ticket_clock()
            if self._health and now - self._health[0] < HEALTH_CACHE_SECONDS:
                return self._health[1]
            result = health_report(self.data, self.session_info())
            self._health = (now, result)
            return result

    def new_ticket(self) -> str:
        ticket = secrets.token_urlsafe(24)
        with self._ticket_lock:
            self._tickets[ticket] = self.ticket_clock() + TICKET_TTL_SECONDS
        return ticket

    def use_ticket(self, ticket: str) -> bool:
        """True once per ticket, and only before it expires. The comparison does not stop at the first
        differing character."""
        now = self.ticket_clock()
        found = None
        with self._ticket_lock:
            for known, expires in list(self._tickets.items()):
                if expires <= now:
                    del self._tickets[known]  # an unused ticket in a copied URL or the shell history must die
                elif hmac.compare_digest(known.encode(), ticket.encode("utf-8", "replace")):
                    found = known
            if found is not None:
                del self._tickets[found]
        return found is not None

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):  # never wait in the accept thread
            self.shutdown_request(request)  # too many requests in flight
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_server(s3, bucket: str, developer: str, port: int = 0, token: str | None = None,
                limit: int = MAX_JOBS, profile: str | None = None, sessions=None) -> OfficeServer:
    if not 0 <= port <= 65535:
        raise KrError("--port must be between 0 and 65535.")
    if not 1 <= limit <= MAX_JOBS_LIMIT:
        raise KrError(f"--limit must be between 1 and {MAX_JOBS_LIMIT}.")
    try:
        return OfficeServer(port, OfficeData(s3, bucket, developer, max_jobs=limit, profile=profile),
                            token or secrets.token_urlsafe(24), sessions)
    except OSError as error:
        raise KrError(f"Can't listen on 127.0.0.1:{port}: {error}") from error


def _can_open_browser() -> bool:
    """On Linux a browser is opened only with a display (a text browser would take over an SSH terminal)."""
    if not sys.platform.startswith("linux"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run_office(s3, bucket: str, developer: str, port: int = 0, open_browser: bool = True, limit: int = MAX_JOBS,
               profile: str | None = None, sessions=None) -> int:
    server = make_server(s3, bucket, developer, port, limit=limit, profile=profile, sessions=sessions)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # Default: a single-use ticket URL, swapped for a cookie by a redirect, so the token is never printed or
    # passed to the browser launcher. KR_OFFICE_SHOW_TOKEN=1 gives the older URL that holds the token.
    url = f"{base}/?token={server.token}" if os.environ.get(SHOW_TOKEN_ENV) == "1" else f"{base}/open/{server.new_ticket()}"
    print(url, flush=True)
    say("Nightshift office is read-only and reads the S3 copy of your jobs, so it can lag a few seconds. Ctrl+C stops it.")
    say("Do not share this link: it opens your office.")
    if open_browser and _can_open_browser():
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 (no browser to open is not a reason to stop: the URL is printed)
            say("Could not open a browser. Open the URL above yourself.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("\nStopped.")
    finally:
        server.server_close()
    return 0
