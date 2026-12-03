"""kr office: a read-only local web server that shows your jobs, read from the S3 copy of the job folders.

Standard library only. It binds 127.0.0.1, needs a random token, checks the Host header (DNS rebinding)
and never starts an AgentCore session: every byte comes from s3://<bucket>/agents/users/<developer>/jobs/.
"""

from __future__ import annotations

import concurrent.futures
import hmac
import json
import os
import re
import secrets
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import BotoCoreError, ClientError

from .aws import HEARTBEAT_STALE_SECONDS, job_prefix, read_beat
from .commands import ROLES, _s3_text, say
from .config import KrError

MAX_JOBS = 30
TAIL_BYTES = 16 * 1024
HEAD_BYTES = 8 * 1024  # the start of a long log, read once per job for a branch or link printed early
MAX_LOG_BYTES = 64 * 1024
JOBS_CACHE_SECONDS = 5.0
FAILURE_CACHE_SECONDS = 3.0  # a failed listing is not retried by every request of every tab
FINISHED_CACHE_SECONDS = 60.0
LOG_SETTLE_SECONDS = 10.0  # the synced log can lag the exit_code object by a few seconds
JOB_ID = re.compile(r"^j\d{8}-\d{6}-[0-9a-f]{4,6}$")  # 6 hex digits since the client change; older ids have 4
STATIC_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")
SUMMARY_CHARS = 120
PROMPT_CHARS = 4000  # full text for the details panel; the list view uses the first line
LAST_LINE_CHARS = 160
BLOCKED_MARK = "kr-guard BLOCKED"
SOCKET_TIMEOUT_SECONDS = 15
REQUEST_QUEUE_SIZE = 16
MAX_REQUEST_THREADS = 32  # concurrent request threads; further connections wait, then are dropped
THREAD_WAIT_SECONDS = 5.0
HIDE_TOKEN_ENV = "KR_OFFICE_HIDE_TOKEN"  # "1": print and open a one-time URL instead of one holding the token
CSP = ("default-src 'none'; script-src {script}; style-src 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
STATIC_TYPES = {".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".json": "application/json",
                ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}  # not the OS registry
INDEX_TOKEN = "__KR_TOKEN__"  # placeholders in index.html, filled in when the page is served
INDEX_NONCE = "__KR_NONCE__"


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
    """(text, LastModified as epoch seconds or None) of the exit_code object; ("", None) when it is missing."""
    try:
        reply = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return "", None
        raise
    modified = reply.get("LastModified")
    return reply["Body"].read().decode("utf-8", errors="replace").strip(), modified.timestamp() if modified else None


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


def classify(lines: list[str]) -> dict:
    """activity-related fields from log lines: last_line, tools, subagents, blocked and the log-based activity."""
    tools = subagents = blocked = 0
    last_tool: str | None = None  # the last [tool] line that is not [tool] status
    any_tool = False
    for line in lines:
        if BLOCKED_MARK in line:
            blocked += 1
        elif line.startswith("[tool]"):
            any_tool = True
            if line.startswith("[tool] status"):
                continue
            last_tool = line
            if line.startswith("[tool] Sub-agent"):
                subagents += 1
            else:
                tools += 1
    if any(BLOCKED_MARK in line for line in lines[-5:]):
        activity = "blocked"
    elif last_tool is not None and last_tool.startswith("[tool] Sub-agent"):
        activity = "subagent"
    elif any_tool:
        activity = "tool"
    else:
        activity = "thinking"
    return {"activity": activity, "last_line": lines[-1][:LAST_LINE_CHARS] if lines else "",
            "tools": tools, "subagents": subagents, "blocked": blocked}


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
    pushed = [m.rstrip("./") for m in PUSHED_REF.findall(text)]
    if pushed:
        return pushed[-1]
    found = [m.group(1).rstrip("./") for url in _github_urls(text, slugs) if (m := LINK_BRANCH.search(url))
             and COMPARE_URL.fullmatch(url)]
    return found[-1] if found else None


def read_meta(s3, bucket: str, prefix: str) -> dict:
    """The parts of a job that never change once written: its spec and started_at."""
    try:
        spec = json.loads(_s3_text(s3, bucket, prefix + "spec.json") or "{}")
    except ValueError:
        spec = {}
    return {"spec": spec if isinstance(spec, dict) else {},
            "started_at": (_s3_text(s3, bucket, prefix + "started_at") or "").strip()}


def read_job(s3, bucket: str, prefix: str, now: float, meta: dict | None = None) -> dict:
    """One JOB object. meta, when given, is the result of read_meta from an earlier read.

    It also remembers a finished job's exit code in meta, so later reads skip that request."""
    job_id = prefix.rstrip("/").rsplit("/", 1)[-1]
    meta = meta or read_meta(s3, bucket, prefix)
    spec = meta["spec"]
    code_text = meta.get("exit_code")
    if not code_text:
        code_text, meta["exit_at"] = _exit_code_object(s3, bucket, prefix + "exit_code")
    if code_text:
        meta["exit_code"] = code_text  # a job's exit code never changes
    exit_code: int | None = None
    if code_text:
        state = "finished"
        try:
            exit_code = int(code_text)
        except ValueError:
            exit_code = None
    else:
        beat = read_beat(lambda key: _s3_text(s3, bucket, key), prefix) or 0
        state = "running" if now - beat < HEARTBEAT_STALE_SECONDS else "stale"
    data, start, _ = _ranged(s3, bucket, prefix + "output.log", f"bytes=-{TAIL_BYTES + 1}")
    tail = _tail_lines(data, start)
    info = classify(tail)
    text = "\n".join(tail)
    head = _head_text(s3, bucket, prefix, start, meta)
    if state == "finished":
        info["activity"] = "done" if exit_code == 0 else "failed"
    repo = spec.get("repo")
    slugs = job_slugs(spec)
    mode = spec.get("mode")
    role, role_source = _role(spec)
    full = str(spec.get("command") or spec.get("prompt") or "")
    return {"id": job_id, "short": job_id[-4:], "role": role, "role_source": role_source, "mode": mode if mode in ("run", "resume", "exec")
            else "run", "repo": repo.get("slug") if isinstance(repo, dict) else None,
            "summary": _first_line(full)[:SUMMARY_CHARS], "prompt": full[:PROMPT_CHARS],
            "state": state, "exit_code": exit_code, "started_at": meta["started_at"], **info,
            "branch": parse_branch(text, slugs) or (parse_branch(head, slugs) if head else None),
            "links": _merge_links(parse_links(text, slugs), parse_links(head, slugs) if head else None)}


def _head_text(s3, bucket: str, prefix: str, tail_start: int, meta: dict) -> str:
    """The first HEAD_BYTES of a log whose tail read began later, else "". Read once and kept in meta."""
    if tail_start <= 0:
        return ""  # the tail already covers the whole log
    if "head" not in meta:
        data, _, _ = _ranged(s3, bucket, prefix + "output.log", f"bytes=0-{HEAD_BYTES - 1}")
        meta["head"] = data.decode("utf-8", errors="replace")
    return meta["head"]


def _merge_links(tail: dict, head: dict | None) -> dict:
    """Links from the tail win (they are the latest); the head fills in what the tail does not show."""
    return {key: tail[key] or (head or {}).get(key) for key in tail}


def _first_line(text: str) -> str:
    return next((ln.strip() for ln in text.splitlines() if ln.strip()), "")


class OfficeData:
    """Reads jobs and logs from S3. /api/jobs is cached for 5 s so several tabs share one read."""

    def __init__(self, s3, bucket: str, developer: str, clock=time.monotonic):
        self.s3, self.bucket, self.developer, self.clock = s3, bucket, developer, clock
        self._lock = threading.Lock()
        self._cache: tuple[float, dict] | None = None
        self._meta: dict[str, dict] = {}  # job id -> spec and started_at, which never change
        self._finished: dict[str, tuple[float, dict]] = {}
        self._last: dict[str, dict] = {}  # job id -> the last job read without an error
        self._failure: tuple[float, Exception] | None = None

    def jobs(self) -> dict:
        with self._lock:
            if self._cache and self.clock() - self._cache[0] < JOBS_CACHE_SECONDS:
                return self._cache[1]
            if self._failure and self.clock() - self._failure[0] < FAILURE_CACHE_SECONDS:
                raise self._failure[1]
            try:
                result = self._load_jobs()
            except Exception as error:
                self._failure = (self.clock(), error)
                raise
            self._failure = None
            self._cache = (self.clock(), result)
            return result

    def _load_jobs(self) -> dict:
        base = job_prefix(self.developer)
        prefixes: list[str] = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=base, Delimiter="/"):
            prefixes += [entry["Prefix"] for entry in page.get("CommonPrefixes", [])]
        # job IDs start with a UTC timestamp; other folders (such as latest/) must not take a place
        ids = [p for p in prefixes if JOB_ID.fullmatch(p.rstrip("/").rsplit("/", 1)[-1])]
        newest = sorted(ids, reverse=True)[:MAX_JOBS]
        now, tick = time.time(), self.clock()

        def one(prefix: str) -> dict:
            job_id = prefix.rstrip("/").rsplit("/", 1)[-1]
            cached = self._finished.get(job_id)
            if cached and tick - cached[0] < FINISHED_CACHE_SECONDS:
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
                return {**(self._last.get(job_id) or _stub_job(job_id)), "error": _s3_message(error)}
            self._last[job_id] = job
            exit_at = (self._meta.get(job_id) or meta).get("exit_at")
            settled = exit_at is None or time.time() - exit_at >= LOG_SETTLE_SECONDS  # the log may still be syncing
            if job["state"] == "finished" and settled:
                self._finished[job_id] = (tick, job)
            return job

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(one, newest))
        keep = {prefix.rstrip("/").rsplit("/", 1)[-1] for prefix in newest}
        for table in (self._meta, self._finished, self._last):
            for stale in set(table) - keep:
                del table[stale]
        return {"generated_at": time.time(), "developer": self.developer, "jobs": jobs}

    def log(self, job_id: str, offset: int) -> dict:
        prefix = job_prefix(self.developer, job_id)
        key = prefix + "output.log"
        # exit_code first: reading it after the log could report done while the job's last bytes arrived
        # between the two reads. The synced log can still lag the exit_code object, so a job counts as
        # done only once that object is LOG_SETTLE_SECONDS old.
        code_text, exit_at = _exit_code_object(self.s3, self.bucket, prefix + "exit_code")
        finished = bool(code_text) and (exit_at is None or time.time() - exit_at >= LOG_SETTLE_SECONDS)
        if offset == -1:
            data, start, total = _ranged(self.s3, self.bucket, key, f"bytes=-{TAIL_BYTES}")
            skip = 0
            while skip < min(len(data), 3) and data[skip] & 0xC0 == 0x80:  # started inside a UTF-8 character
                skip += 1
            data, start = data[skip:], start + skip
        else:
            data, start, total = _ranged(self.s3, self.bucket, key, f"bytes={offset}-{offset + MAX_LOG_BYTES - 1}",
                                         empty_total=offset)
        end = start + len(data)
        at_end = end >= total
        if not (at_end and finished):
            data = _complete_utf8(data)  # keep a split character for the next read
        end = start + len(data)
        return {"text": data.decode("utf-8", errors="replace"), "offset": end,
                "done": finished and at_end and end >= total}


def _s3_message(error: Exception) -> str:
    code = error.response.get("Error", {}).get("Code") if isinstance(error, ClientError) else None
    return f"Couldn't read from S3{f' ({code})' if code else ''}."


def _stub_job(job_id: str) -> dict:
    """A placeholder for a job that could not be read and has no earlier good read."""
    return {"id": job_id, "short": job_id[-4:], "role": "dev", "role_source": "inferred", "mode": "run", "repo": None,
            "summary": "", "state": "stale", "exit_code": None, "started_at": "", "activity": "thinking",
            "last_line": "", "tools": 0, "subagents": 0, "blocked": 0, "branch": None,
            "links": {"compare": None, "pr": None}}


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

    def log_message(self, *args) -> None:  # request lines hold the token; keep the terminal quiet
        pass

    def _send(self, status: int, body: bytes, content_type: str, no_store: bool = False, cookie: bool = False,
              script_src: str = "'none'", location: str | None = None) -> None:
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP.format(script=script_src))
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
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
        try:
            self._route()
        except (BotoCoreError, ClientError) as error:
            self._error(HTTPStatus.BAD_GATEWAY, _s3_message(error))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001 (a request must never print a traceback or kill the server)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal error.")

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
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        if path == "/":
            # a stale ?token= (an old bookmark) must not hide a valid cookie
            if not (self._token_ok((query.get("token") or [None])[0]) or self._token_ok(self._cookie_token())):
                return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
            return self._index()
        if path.startswith("/open/"):
            # one-time ticket: sets the cookie and redirects to a URL without any secret in it
            if not self.server.use_ticket(path[len("/open/"):]):
                return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
            return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", no_store=True, cookie=True, location="/")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if not STATIC_NAME.fullmatch(name) or not name.strip("."):
                return self._error(HTTPStatus.NOT_FOUND, "Not found.")
            return self._static(name)
        if path.startswith("/api/"):
            if not self._token_ok(self.headers.get("X-Kr-Token")):
                return self._error(HTTPStatus.FORBIDDEN, "Forbidden.")
            if path == "/api/jobs":
                return self._json(HTTPStatus.OK, self.server.data.jobs())
            match = re.fullmatch(r"/api/jobs/([^/]+)/log", path)
            if match:
                return self._log(match.group(1), query)
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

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
        self._json(HTTPStatus.OK, self.server.data.log(job_id, offset))

    def _index(self) -> None:
        """The page, with the token and a per-response script nonce filled in (so a cookie-only reload works)."""
        target = resources.files("kiro_remote").joinpath("office_static", "index.html")
        nonce = secrets.token_urlsafe(16)
        page = target.read_text(encoding="utf-8").replace(INDEX_TOKEN, self.server.token).replace(INDEX_NONCE, nonce)
        self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8", no_store=True, cookie=True,
                   script_src=f"'nonce-{nonce}'")

    def _static(self, name: str, no_store: bool = False, cookie: bool = False) -> None:
        folder = resources.files("kiro_remote").joinpath("office_static")
        target = folder.joinpath(name)
        if not target.is_file():
            return self._error(HTTPStatus.NOT_FOUND, "Not found.")
        kind = STATIC_TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        if kind.startswith("text/") or kind in ("application/javascript", "application/json"):
            kind += "; charset=utf-8"
        self._send(HTTPStatus.OK, target.read_bytes(), kind, no_store=no_store, cookie=cookie)


TICKET_TTL_SECONDS = 600  # a /open/ ticket that nobody used in this time stops working


class OfficeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows SO_REUSEADDR lets another process share the port
    request_queue_size = REQUEST_QUEUE_SIZE

    def __init__(self, port: int, data: OfficeData, token: str):
        super().__init__(("127.0.0.1", port), Handler)
        self.data, self.token = data, token
        self._slots = threading.BoundedSemaphore(MAX_REQUEST_THREADS)
        self._tickets: dict[str, float] = {}
        self.ticket_clock = time.monotonic
        self._ticket_lock = threading.Lock()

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
        if not self._slots.acquire(timeout=THREAD_WAIT_SECONDS):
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


def make_server(s3, bucket: str, developer: str, port: int = 0, token: str | None = None) -> OfficeServer:
    if not 0 <= port <= 65535:
        raise KrError("--port must be between 0 and 65535.")
    try:
        return OfficeServer(port, OfficeData(s3, bucket, developer), token or secrets.token_urlsafe(24))
    except OSError as error:
        raise KrError(f"Can't listen on 127.0.0.1:{port}: {error}") from error


def run_office(s3, bucket: str, developer: str, port: int = 0, open_browser: bool = True) -> int:
    server = make_server(s3, bucket, developer, port)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # Default: the token URL, as before (the page removes the token from the address bar). With
    # KR_OFFICE_HIDE_TOKEN=1 the URL holds a single-use ticket that is swapped for a cookie by a redirect.
    url = f"{base}/open/{server.new_ticket()}" if os.environ.get(HIDE_TOKEN_ENV) == "1" \
        else f"{base}/?token={server.token}"
    print(url, flush=True)
    say("kr office is read-only and reads the S3 copy of your jobs, so it can lag a few seconds. Ctrl+C stops it.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("\nStopped.")
    finally:
        server.server_close()
    return 0
