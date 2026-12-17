"""Tests for ns office (office.py): a stub S3, the HTTP rules, and a real server on a random port."""

from __future__ import annotations

import datetime
import json
import re
import threading
import time as _time
import urllib.error
import urllib.request
from importlib import resources

import pytest
from botocore.exceptions import ClientError

from nightshift import cli, office

DEV = "jane-doe"
BUCKET = "bkt"
J1 = "j20261203-225737-7fcd"
J2 = "j20261203-230000-0a1b"
J3 = "j20261203-231000-ffff"


def key(job, name):
    return f"agents/users/{DEV}/jobs/{job}/{name}"


class Body:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


class StubS3:
    """Just enough S3: objects in a dict, prefix listing, and single-range GETs."""

    def __init__(self, objects=None):
        self.objects: dict[str, bytes] = objects or {}
        self.gets: list[tuple[str, str | None]] = []
        self.error: Exception | None = None
        self.modified: dict[str, datetime.datetime] = {}  # key -> LastModified, when a test sets one
        self.metadata: dict[str, dict] = {}  # key -> user metadata of the object
        self.key_errors: dict[str, Exception] = {}  # key -> error raised for that key only
        self.listings: list[str] = []  # the StartAfter of every folder listing ("" for a full one)
        self.not_modified = 0  # conditional GETs answered with 304
        self.server_now: datetime.datetime | None = None  # when set, whole-object replies carry this as S3's Date header

    def put(self, job, name, data):
        self.objects[key(job, name)] = data.encode() if isinstance(data, str) else data

    def get_object(self, Bucket, Key, Range=None, IfNoneMatch=None):
        self.gets.append((Key, Range))
        if self.error:
            raise self.error
        if Key in self.key_errors:
            raise self.key_errors[Key]
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        data = self.objects[Key]
        etag = f'"{hash(data) & 0xffffffff:x}"'
        if IfNoneMatch and IfNoneMatch == etag:
            self.not_modified += 1
            raise ClientError({"Error": {"Code": "304"}}, "GetObject")
        if Range is None:
            reply = {"Body": Body(data), "ETag": etag, "Metadata": self.metadata.get(Key, {})}
            if Key in self.modified:
                reply["LastModified"] = self.modified[Key]
            if self.server_now:
                reply["ResponseMetadata"] = {"HTTPHeaders": {"date": self.server_now.strftime("%a, %d %b %Y %H:%M:%S GMT")}}
            return reply
        spec = Range.removeprefix("bytes=")
        first, last = spec.split("-")
        if first == "":
            if not data:
                raise ClientError({"Error": {"Code": "InvalidRange"}}, "GetObject")
            start, end = max(len(data) - int(last), 0), len(data) - 1
        else:
            start, end = int(first), min(int(last), len(data) - 1)
            if start >= len(data):
                raise ClientError({"Error": {"Code": "InvalidRange"}}, "GetObject")
        return {"Body": Body(data[start:end + 1]), "ContentRange": f"bytes {start}-{end}/{len(data)}"}

    def get_paginator(self, name):
        stub = self

        class Pager:
            def paginate(self, Bucket, Prefix, Delimiter, StartAfter=""):
                if stub.error:
                    raise stub.error
                stub.listings.append(StartAfter)
                seen = sorted({k[len(Prefix):].split("/")[0] for k in stub.objects
                               if k.startswith(Prefix) and k > StartAfter})
                return [{"CommonPrefixes": [{"Prefix": f"{Prefix}{name}/"} for name in seen]}]

        return Pager()


def finished_job(s3, job, code="0", spec=None, log="hello\n"):
    s3.put(job, "spec.json", json.dumps(spec or {"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r"}}))
    s3.put(job, "exit_code", code)
    s3.put(job, "started_at", "2026-12-03T22:57:37Z")
    s3.put(job, "output.log", log)


@pytest.fixture
def s3():
    return StubS3()


@pytest.fixture
def server(s3):
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)  # default 0.5 s makes every shutdown wait
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def call(srv, path, headers=None, host=None, method="GET"):
    port = srv.server_address[1]
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}, method=method)
    if host is not None:
        req.remove_header("Host")
        req.add_unredirected_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=10) as reply:
            return reply.status, reply.headers, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def api(srv, path, **kw):
    status, headers, body = call(srv, path, {"X-Kr-Token": "tok"}, **kw)
    return status, headers, json.loads(body)


# ------------------------------------------------------------------ pure rules


def lines(*text):
    return list(text)


def test_classify_activity_rules():
    assert office.classify(lines("hello"))["activity"] == "thinking"
    assert office.classify(lines("[tool] Read a.py", "text"))["activity"] == "tool"
    assert office.classify(lines("[tool] Sub-agent: x", "text"))["activity"] == "subagent"
    assert office.classify(lines("[tool] Sub-agent: x", "[tool] Read a"))["activity"] == "tool"
    assert office.classify(lines("[tool] Sub-agent: x", "[tool] status"))["activity"] == "subagent"
    assert office.classify(lines("a", "kr-guard BLOCKED push", "b"))["activity"] == "blocked"
    old_block = ["kr-guard BLOCKED x"] + ["line"] * 5
    assert office.classify(old_block)["activity"] == "thinking"


def test_classify_counts_and_last_line():
    info = office.classify(lines("[tool] Read a", "[tool] status ok", "[tool] Sub-agent: a", "kr-guard BLOCKED x",
                                 "[tool] Write b", "z" * 300))
    assert (info["tools"], info["subagents"], info["blocked"]) == (2, 1, 1)
    assert info["last_line"] == "z" * 160
    assert office.classify([])["last_line"] == ""


def test_tail_lines_drops_the_partial_first_line_and_blank_lines():
    assert office._tail_lines(b"cut\n\nfull\nnext\n", 100) == ["full", "next"]
    assert office._tail_lines(b"first\n\nnext\n", 0) == ["first", "next"]


# ------------------------------------------------------------------ jobs


def test_jobs_fields_order_and_limit(server, s3):
    finished_job(s3, J1, "0", log="[tool] Read x\n[tool] Sub-agent: y\ndone\n")
    s3.put(J2, "spec.json", json.dumps({"mode": "exec", "command": "npm test " + "x" * 200}))
    s3.put(J2, "heartbeat", str(int(__import__("time").time())))
    s3.put(J2, "started_at", "2026-12-03T23:00:00Z")
    s3.put(J2, "output.log", "running tests\n[tool] Read a\n")
    status, headers, data = api(server, "/api/jobs")
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert data["developer"] == DEV and isinstance(data["generated_at"], float)
    assert [j["id"] for j in data["jobs"]] == [J2, J1]
    running, done = data["jobs"]
    assert running.pop("elapsed") > 0 and 0 <= running.pop("beat_age") <= 5  # both depend on the clock
    assert running == {"id": J2, "short": "0a1b", "role": "ops", "role_source": "inferred",
                       "mode": "exec", "repo": None, "engine": None, "engine_unavailable": None,
                       "summary": "npm test " + "x" * 110 + "\u2026", "prompt": "npm test " + "x" * 200, "state": "running", "exit_code": None,
                       "started_at": "2026-12-03T23:00:00Z", "activity": "tool", "last_line": "[tool] Read a", "last_tool": "Read a",
                       "tools": 1, "subagents": 0, "blocked": 0,
                       "branch": None, "branch_source": None, "links": {"compare": None, "pr": None}, "result": None,
                       "elapsed_approx": False, "batch": None, "blocked_last": None, "subagent_names": [],
                       "error_line": None, "tests": None, "model": None, "base": None, "resume_of": None,
                       "flow": None, "step": None, "task": None, "round": 0, "depends_on": []}
    assert done["state"] == "finished" and done["exit_code"] == 0 and done["activity"] == "done"
    assert done["role"] == "dev" and done["repo"] == "o/r" and (done["tools"], done["subagents"]) == (1, 1)


def test_summary_is_the_first_line_and_prompt_is_the_full_text(server, s3):
    long_prompt = "First line\n\n" + "detail " * 1000
    finished_job(s3, J1, spec={"mode": "run", "prompt": long_prompt, "repo": {"slug": "o/r"}})
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["summary"] == "First line"
    assert job["prompt"] == long_prompt[:office.PROMPT_CHARS]

def test_jobs_show_the_engine_and_why_it_was_unavailable(server, s3):
    finished_job(s3, J1, "1", spec={"mode": "run", "prompt": "a", "repo": {"slug": "o/r"}, "engine": "claude"})
    s3.put(J1, "result.json", json.dumps({"status": "clean", "engine_unavailable": {"reason": "bedrock-throttle",
                                                                                     "engine": "claude", "message": "Bedrock is throttling requests"}}))
    finished_job(s3, J2, "0", spec={"mode": "run", "prompt": "b", "repo": {"slug": "o/r"}})
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert jobs[J1]["engine"] == "claude"
    assert jobs[J1]["engine_unavailable"] == {"reason": "bedrock-throttle", "message": "Bedrock is throttling requests"}
    assert jobs[J2]["engine"] == "kiro" and jobs[J2]["engine_unavailable"] is None


def test_a_summary_cut_at_120_characters_ends_with_an_ellipsis(server, s3):
    finished_job(s3, J1, "0", spec={"mode": "run", "prompt": "w" * 300})
    finished_job(s3, J2, "0", spec={"mode": "run", "prompt": "y" * 120})
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert jobs[J1]["summary"] == "w" * 119 + "\u2026" and len(jobs[J1]["summary"]) == 120
    assert jobs[J2]["summary"] == "y" * 120  # exactly 120 is not cut: no ellipsis


def test_jobs_returns_at_most_30_newest(server, s3):
    for n in range(35):
        finished_job(s3, f"j20261203-2200{n:02d}-abcd", "0")
    _, _, data = api(server, "/api/jobs")
    ids = [j["id"] for j in data["jobs"]]
    assert len(ids) == 30 and ids == sorted(ids, reverse=True) and ids[0].endswith("-abcd")
    assert ids[0] == "j20261203-220034-abcd"


def test_jobs_report_the_total_and_load_older_ones_up_to_a_cap(server, s3):
    for n in range(35):
        finished_job(s3, f"j20261203-2200{n:02d}-abcd", "0")
    data = api(server, "/api/jobs")[2]
    assert (len(data["jobs"]), data["total"], data["limit"]) == (30, 35, 30)
    more = api(server, "/api/jobs?limit=33")[2]
    assert (len(more["jobs"]), more["total"], more["limit"]) == (33, 35, 33)
    assert len(api(server, "/api/jobs?limit=500")[2]["jobs"]) == 35  # clamped to 100, and only 35 exist
    assert api(server, "/api/jobs?limit=500")[2]["limit"] == office.MAX_JOBS_LIMIT
    for bad in ("abc", "-5", "0", "1.5", "%C2%B2", "99999999999"):
        assert api(server, "/api/jobs?limit=" + bad)[2]["limit"] == 30, bad
    assert api(server, "/api/jobs?limit=5")[2]["limit"] == 30  # never fewer than the server's own limit


def test_jobs_ignores_folders_that_are_not_job_ids(server, s3):
    finished_job(s3, J1, "0")
    s3.put("latest", "spec.json", "{}")
    s3.put("zzz-notes", "spec.json", "{}")
    for n in range(30):
        finished_job(s3, f"j20261203-2200{n:02d}-abcd", "0")
    ids = [j["id"] for j in api(server, "/api/jobs")[2]["jobs"]]
    assert "latest" not in ids and "zzz-notes" not in ids and len(ids) == 30
    assert J1 in ids


def test_branch_and_pr_link_printed_early_survive_a_long_log(server, s3):
    early = ("kr: pushed refs/heads/agent/early-fix\n"
             "https://github.com/o/r/pull/7\n")
    finished_job(s3, J1, "0", log=early + ("filler line\n" * 3000) + "last line\n")
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["branch"] == "agent/early-fix" and job["links"]["pr"] == "https://github.com/o/r/pull/7"
    assert job["last_line"] == "last line"
    head_reads = [r for k, r in s3.gets if k == key(J1, "output.log") and r == f"bytes=0-{office.HEAD_BYTES - 1}"]
    api(server, "/api/jobs")
    assert len(head_reads) == 1  # small ranged read, and only once per job


def test_tail_links_win_over_head_links(server, s3):
    log = ("https://github.com/o/r/pull/1\n" + "x\n" * 9000 + "https://github.com/o/r/pull/2\n")
    finished_job(s3, J1, "0", log=log)
    assert api(server, "/api/jobs")[2]["jobs"][0]["links"]["pr"] == "https://github.com/o/r/pull/2"


def test_short_log_needs_no_head_read(server, s3):
    finished_job(s3, J1, "0", log="https://github.com/o/r/pull/3\n")
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["links"]["pr"] == "https://github.com/o/r/pull/3"
    assert all(r != f"bytes=0-{office.HEAD_BYTES - 1}" for _, r in s3.gets)


def test_failed_stale_blocked_and_role_defaults(server, s3):
    finished_job(s3, J1, "2", spec={"mode": "run", "prompt": "p", "role": "judge"})
    s3.put(J2, "spec.json", json.dumps({"mode": "run", "prompt": "p", "role": "wizard"}))
    s3.put(J2, "heartbeat", "1")
    s3.put(J2, "output.log", "x\nkr-guard BLOCKED push to main\n")
    s3.put(J3, "spec.json", json.dumps({"mode": "run", "prompt": "p", "role": "qa"}))
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert (jobs[J1]["role"], jobs[J1]["activity"], jobs[J1]["exit_code"]) == ("board", "failed", 2)
    assert (jobs[J2]["role"], jobs[J2]["state"], jobs[J2]["activity"], jobs[J2]["blocked"]) == \
        ("dev", "stale", "blocked", 1)
    assert jobs[J3]["role"] == "qa" and jobs[J3]["activity"] == "thinking" and jobs[J3]["last_line"] == ""


def test_jobs_tail_is_a_ranged_read_and_drops_the_cut_line(server, s3):
    log = "A" * 20000 + "\nlast line\n"
    finished_job(s3, J1, "0", log=log)
    _, _, data = api(server, "/api/jobs")
    assert (key(J1, "output.log"), "bytes=-16385") in s3.gets
    assert data["jobs"][0]["last_line"] == "last line"


def test_jobs_are_cached_for_five_seconds(s3):
    now = [100.0]
    srv = office.make_server(s3, BUCKET, DEV, token="tok")
    srv.data.clock = lambda: now[0]
    try:
        s3.put(J1, "spec.json", json.dumps({"mode": "run", "prompt": "p"}))
        s3.put(J1, "heartbeat-live", str(int(__import__("time").time())))  # a running job: the 5 s cache applies
        first = srv.data.jobs()
        reads = len(s3.gets)
        now[0] += 4.9
        assert srv.data.jobs() is first and len(s3.gets) == reads
        now[0] += 0.2
        assert srv.data.jobs() is not first and len(s3.gets) > reads
    finally:
        srv.server_close()


def test_s3_failure_is_a_json_502_without_a_traceback(server, s3):
    s3.error = ClientError({"Error": {"Code": "AccessDenied"}}, "ListObjectsV2")
    status, _, data = api(server, "/api/jobs")
    assert status == 502 and data == {"error": "Couldn't read from S3 (AccessDenied)."}
    status, _, data = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert status == 502 and "Traceback" not in json.dumps(data)


# ------------------------------------------------------------------ log


def test_log_offsets_and_done(server, s3):
    finished_job(s3, J1, "0", log="héllo\nworld\n")
    _, _, first = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert first == {"text": "héllo\nworld\n", "offset": 13, "done": True}
    _, _, rest = api(server, f"/api/jobs/{J1}/log?offset=7")
    assert rest["text"] == "world\n" and rest["offset"] == 13 and rest["done"] is True
    _, _, past = api(server, f"/api/jobs/{J1}/log?offset=13")
    assert past == {"text": "", "offset": 13, "done": True}


def test_log_of_a_running_job_is_not_done_and_a_missing_log_is_empty(server, s3):
    s3.put(J1, "output.log", "partial")
    assert api(server, f"/api/jobs/{J1}/log?offset=0")[2] == {"text": "partial", "offset": 7, "done": False}
    assert api(server, f"/api/jobs/{J2}/log?offset=0")[2] == {"text": "", "offset": 0, "done": False}
    assert api(server, f"/api/jobs/{J2}/log?offset=-1")[2] == {"text": "", "offset": 0, "done": False}


def test_log_is_capped_at_64_kb_and_continues(server, s3):
    finished_job(s3, J1, "0", log="a" * 70000)
    _, _, one = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert len(one["text"]) == 65536 and one["offset"] == 65536 and one["done"] is False
    _, _, two = api(server, f"/api/jobs/{J1}/log?offset={one['offset']}")
    assert len(two["text"]) == 70000 - 65536 and two["done"] is True


def test_log_does_not_split_a_multibyte_character(server, s3):
    s3.put(J1, "output.log", "a" * 65535 + "é" + "tail")
    _, _, one = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert one["text"] == "a" * 65535 and one["offset"] == 65535
    _, _, two = api(server, f"/api/jobs/{J1}/log?offset=65535")
    assert two["text"] == "étail"


def test_log_offset_minus_one_is_the_last_16_kb(server, s3):
    finished_job(s3, J1, "0", log="b" * 20000 + "END")
    _, _, data = api(server, f"/api/jobs/{J1}/log?offset=-1")
    assert len(data["text"]) == 16384 and data["text"].endswith("END")
    assert data["offset"] == 20003 and data["done"] is True


def test_log_rejects_bad_ids_and_offsets(server):
    for path in ("/api/jobs/x/log", "/api/jobs/j20261203-225737-7FCD/log", "/api/jobs/..%2f..%2fx/log",
                 f"/api/jobs/{J1}/log?offset=abc", f"/api/jobs/{J1}/log?offset=-2"):
        assert api(server, path)[0] == 400, path


# ------------------------------------------------------------------ access rules


def test_api_needs_the_token_header(server):
    assert call(server, "/api/jobs")[0] == 403
    assert call(server, "/api/jobs", {"X-Kr-Token": "wrong"})[0] == 403
    assert call(server, f"/api/jobs/{J1}/log", {"X-Kr-Token": "nope"})[0] == 403
    assert call(server, "/api/jobs?token=tok")[0] == 403  # the query token only opens the page
    assert call(server, "/api/nothing", {"X-Kr-Token": "tok"})[0] == 404


def test_host_header_must_be_loopback_with_the_port(server):
    port = server.server_address[1]
    assert api(server, "/api/jobs", host=f"localhost:{port}")[0] == 200
    for host in ("evil.example", f"evil.example:{port}", "127.0.0.1", f"127.0.0.1:{port + 1}", f"localhost.evil:{port}"):
        assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, host=host)[0] == 403, host
        assert call(server, "/?token=tok", host=host)[0] == 403, host
        assert call(server, "/static/office.js", host=host)[0] == 403, host


def test_index_needs_the_token_in_the_query(server):
    assert call(server, "/")[0] == 403
    assert call(server, "/?token=bad")[0] == 403
    status, headers, body = call(server, "/?token=tok")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", headers["Content-Security-Policy"]).group(1)
    assert body.decode() == office.render_index("tok", nonce)


def test_static_files_need_no_token_but_only_safe_names(server, tmp_path):
    assert call(server, "/static/office.js")[0] == 200
    assert call(server, "/static/index.html")[0] == 404 and call(server, "/static/INDEX.HTML")[0] == 404
    for name in ("..", ".", "...", "a/b", "nope.js", "%2e%2e%2fsecret", "a%2fb", "x%20y"):
        assert call(server, f"/static/{name}")[0] == 404, name
    assert call(server, "/static/")[0] == 404


def test_only_get_is_allowed(server):
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, method="POST")[0] == 405


# ------------------------------------------------------------------ packaging, start-up, CLI


def test_the_page_ships_inside_the_package():
    page = resources.files("nightshift").joinpath("office_static", "index.html")
    assert page.is_file() and "<html" in page.read_text(encoding="utf-8")


def test_the_server_binds_loopback_only_and_makes_a_long_token(s3):
    srv = office.make_server(s3, BUCKET, DEV)
    other = office.make_server(s3, BUCKET, DEV)
    try:
        assert srv.server_address[0] == "127.0.0.1" and srv.server_address[1] > 0
        assert len(srv.token) >= 32 and srv.token != other.token
    finally:
        srv.server_close()
        other.server_close()


def test_bad_port_is_an_error(s3):
    with pytest.raises(office.KrError):
        office.make_server(s3, BUCKET, DEV, port=70000)


def test_run_office_prints_the_url_opens_the_browser_and_stops_on_ctrl_c(s3, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(office, "_can_open_browser", lambda: True)
    monkeypatch.setattr(office.webbrowser, "open", opened.append)

    def interrupt(self, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(office.OfficeServer, "serve_forever", interrupt)
    assert office.run_office(s3, BUCKET, DEV, 0, True) == 0
    url = capsys.readouterr().out.strip()
    assert url.startswith("http://127.0.0.1:") and "/open/" in url and "token" not in url and opened == [url]
    assert office.run_office(s3, BUCKET, DEV, 0, False) == 0 and opened == [url]


def test_cli_office_passes_port_and_browser_flag(monkeypatch):
    seen = {}
    from nightshift import commands as c

    class FakeCtx:
        def __init__(self, *a):
            pass

    monkeypatch.setattr(c, "Context", FakeCtx)
    monkeypatch.setattr(c, "cmd_office", lambda ctx, port, browser, limit: seen.update(port=port, browser=browser, limit=limit) or 0)
    assert cli.main(["office", "--port", "8123", "--no-browser"]) == 0
    assert seen == {"port": 8123, "browser": False, "limit": 30}
    assert cli.main(["office"]) == 0 and seen == {"port": 0, "browser": True, "limit": 30}
    assert cli.main(["office", "--limit", "60"]) == 0 and seen["limit"] == 60


def test_cli_roles_match_the_commands_module():
    from nightshift import commands as c

    assert cli.ROLE_CHOICES == c.ROLE_CHOICES


# ------------------------------------------------------------------ roles, branches and links


@pytest.mark.parametrize("role,words", [
    ("board", ["review", "Reviewer", "judge", "council", "audit", "critique"]),
    ("ceo", ["plan", "Planner", "orchestrate", "coordinate", "integrate"]),
    ("qa", ["smoke test", "verify", "Verification", "QA", "test suite"]),
    ("research", ["research", "probe", "investigate", "assess", "survey"]),
])
def test_infer_role_keyword_groups(role, words):
    for word in words:
        assert office.infer_role(f"Please {word} the thing", "run") == role, word


def test_infer_role_default_order_and_exec():
    assert office.infer_role("Fix the bug", "run") == "dev"
    assert office.infer_role("Fix the bug", None) == "dev"
    assert office.infer_role("review the plan", "run") == "board"  # first match wins
    assert office.infer_role("plan then verify", "resume") == "ceo"
    assert office.infer_role("verify and research", "run") == "qa"
    assert office.infer_role("review the plan", "exec") == "ops"  # exec is always ops
    assert office.infer_role("a faqade", "run") == "dev"  # qa is a word, not a substring


def test_role_source_set_versus_inferred(server, s3):
    s3.put(J1, "spec.json", json.dumps({"mode": "run", "prompt": "review it", "role": "dev"}))
    s3.put(J2, "spec.json", json.dumps({"mode": "run", "prompt": "review it"}))
    s3.put(J3, "spec.json", json.dumps({"mode": "run", "prompt": "review it", "role": "wizard"}))
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert (jobs[J1]["role"], jobs[J1]["role_source"]) == ("dev", "set")
    assert (jobs[J2]["role"], jobs[J2]["role_source"]) == ("board", "inferred")
    assert (jobs[J3]["role"], jobs[J3]["role_source"]) == ("board", "inferred")


def test_branch_and_links_in_the_job_object(server, s3):
    finished_job(s3, J1, "0", log="x\nTo github.com:o/r\n * [new branch] a -> agent/one\n"
                 "abc\trefs/heads/agent/one\nhttps://github.com/o/r/pull/7\n")
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["branch"] == "agent/one"
    assert job["links"] == {"compare": None, "pr": "https://github.com/o/r/pull/7"}


def test_branch_from_ls_remote_uses_the_last_match():
    text = "1\trefs/heads/agent/old\nnoise\n2f3a\trefs/heads/agent/office-roles.v2\n"
    assert office.parse_branch(text) == "agent/office-roles.v2"
    assert office.parse_branch("refs/heads/main\n") is None
    assert office.parse_branch("") is None


def test_branch_from_compare_and_pull_new_links():
    assert office.parse_branch("https://github.com/o/r/compare/main...agent/x-1?expand=1") == "agent/x-1"
    assert office.parse_branch("https://github.com/o/r/compare/agent/y") == "agent/y"
    assert office.parse_branch("see https://github.com/o/r/pull/new/agent/z.") == "agent/z"
    assert office.parse_branch("https://github.com/o/r/compare/main...feature") is None
    # refs/heads wins over a link, even an earlier one
    assert office.parse_branch("refs/heads/agent/a\nhttps://github.com/o/r/pull/new/agent/b") == "agent/a"


def test_links_compare_and_pr_take_the_last_of_each():
    text = ("https://github.com/o/r/compare/main...agent/a\nhttps://github.com/o/r/pull/new/agent/b\n"
            "https://github.com/o/r/pull/3 and https://github.com/o/r/pull/12")
    assert office.parse_links(text) == {"compare": "https://github.com/o/r/pull/new/agent/b",
                                        "pr": "https://github.com/o/r/pull/12"}
    assert office.parse_links("nothing") == {"compare": None, "pr": None}


def test_links_trim_trailing_punctuation_and_markdown():
    for wrapped in ("(%s)", "[%s]", "<%s>", "`%s`", "**%s**", "%s,", "%s.", "%s;", "'%s'", '"%s".', "[x](%s)."):
        got = office.parse_links("PR: " + wrapped % "https://github.com/o/r/pull/9")
        assert got["pr"] == "https://github.com/o/r/pull/9", wrapped
    assert office.parse_links("<https://github.com/o/r/compare/main...agent/a>.")["compare"] == \
        "https://github.com/o/r/compare/main...agent/a"


def test_links_ignore_other_hosts_and_schemes():
    text = ("http://github.com/o/r/pull/1 https://gitlab.com/o/r/pull/2 https://example.com/o/r/pull/3 "
            "https://github.com.evil.io/o/r/pull/4 https://github.com/o/r/issues/5")
    assert office.parse_links(text) == {"compare": None, "pr": None}


def test_links_are_capped_at_300_characters():
    base = "https://github.com/o/r/compare/main...agent/"
    ok = base + "a" * (300 - len(base))
    too_long = base + "a" * (301 - len(base))
    assert len(ok) == 300 and office.parse_links(ok)["compare"] == ok
    assert office.parse_links(too_long)["compare"] is None
    assert office.parse_links(f"{ok}\n{too_long}")["compare"] == ok


# ------------------------------------------------------------------ audit fixes


def test_links_and_branch_only_from_the_jobs_own_repository_or_fork(server, s3):
    log = ("https://github.com/evil/x/pull/1\nhttps://github.com/evil/x/compare/main...agent/evil\n"
           "https://github.com/A/B/pull/5\nhttps://github.com/me/b/compare/main...agent/mine\n"
           "https://github.com/evil/x/pull/9\n")
    spec = {"mode": "run", "prompt": "p", "repo": {"slug": "a/b", "fork": "https://github.com/Me/B.git"}}
    finished_job(s3, J1, "0", spec=spec, log=log)
    finished_job(s3, J2, "0", spec=spec, log="https://github.com/evil/x/pull/1\nhttps://github.com/evil/x/pull/new/agent/e\n")
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    job, other = jobs[J1], jobs[J2]
    assert job["links"] == {"compare": "https://github.com/me/b/compare/main...agent/mine",
                            "pr": "https://github.com/A/B/pull/5"}
    assert job["branch"] == "agent/mine"
    assert other["links"] == {"compare": None, "pr": None} and other["branch"] is None


def test_job_without_a_repo_gets_no_links(server, s3):
    finished_job(s3, J1, "0", spec={"mode": "exec", "command": "ls"}, log="https://github.com/o/r/pull/1\n")
    assert api(server, "/api/jobs")[2]["jobs"][0]["links"] == {"compare": None, "pr": None}


def test_log_reads_exit_code_before_the_log(server, s3):
    finished_job(s3, J1, "0", log="abc\n")
    s3.gets.clear()
    api(server, f"/api/jobs/{J1}/log?offset=0")
    names = [k.rsplit("/", 1)[-1] for k, _ in s3.gets]
    assert names.index("exit_code") < names.index("output.log")


def test_log_is_not_done_when_the_job_finishes_between_the_two_reads(s3):
    finished_job(s3, J1, "0", log="abc\n")
    del s3.objects[key(J1, "exit_code")]
    real = s3.get_object

    def finish_after_log_read(Bucket, Key, Range=None):
        reply = real(Bucket, Key, Range)
        if Key.endswith("/output.log"):  # the job writes its last bytes and exits just after this read
            s3.put(J1, "output.log", "abc\nlast\n")
            s3.put(J1, "exit_code", "0")
        return reply

    s3.get_object = finish_after_log_read
    data = office.OfficeData(s3, BUCKET, DEV)
    first = data.log(J1, 0)
    assert first["text"] == "abc\n" and first["done"] is False
    second = data.log(J1, first["offset"])
    assert second["text"] == "last\n" and second["done"] is True


def raw_request(srv, payload: bytes, wait=10.0) -> bytes:
    """Send payload and read until the server closes the connection; a server that keeps it open fails."""
    import socket

    with socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5) as sock:
        sock.sendall(payload)
        sock.settimeout(wait)
        chunks = []
        try:
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        except TimeoutError:
            pytest.fail(f"the server did not close the connection within {wait} s")
        return b"".join(chunks)


def test_a_post_body_is_not_parsed_as_a_second_request(server):
    port = server.server_address[1]
    smuggled = b"GET /api/jobs HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Kr-Token: tok\r\n\r\n" % port
    request = (b"POST /api/jobs HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: %d\r\n\r\n" % (port, len(smuggled))
               + smuggled)
    reply = raw_request(server, request)
    assert reply.count(b"HTTP/1.") == 1 and b"405" in reply.split(b"\r\n")[0]
    assert b"connection: close" in reply.lower()


def test_a_get_with_a_body_closes_the_connection(server):
    port = server.server_address[1]
    reply = raw_request(server, b"GET /nope HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Length: 5\r\n\r\nhello" % port)
    assert b"connection: close" in reply.lower()


def test_socket_timeout_and_request_queue_are_set():
    assert office.Handler.timeout == office.SOCKET_TIMEOUT_SECONDS == 15
    assert office.OfficeServer.request_queue_size == office.REQUEST_QUEUE_SIZE


def test_jobs_cache_is_five_seconds_and_finished_exit_code_is_read_once(s3):
    assert office.JOBS_CACHE_SECONDS == 5.0
    now = [100.0]
    srv = office.make_server(s3, BUCKET, DEV, token="tok")
    srv.data.clock = lambda: now[0]
    try:
        finished_job(s3, J1, "0")
        srv.data.jobs()
        now[0] += 4.9
        reads = len(s3.gets)
        srv.data.jobs()
        assert len(s3.gets) == reads
        now[0] += office.IDLE_CACHE_SECONDS  # nothing runs: the longer cache
        srv.data._finished.clear()  # force a re-read of the job itself
        s3.gets.clear()
        srv.data.jobs()
        names = [k.rsplit("/", 1)[-1] for k, _ in s3.gets]
        assert "exit_code" not in names and "spec.json" not in names and "output.log" in names
    finally:
        srv.server_close()


def test_one_failing_job_does_not_fail_the_list(server, s3):
    finished_job(s3, J1, "0", log="one\n")
    finished_job(s3, J2, "0", log="two\n")
    real = s3.get_object

    def flaky(Bucket, Key, Range=None):
        if J2 in Key:
            raise ClientError({"Error": {"Code": "SlowDown"}}, "GetObject")
        return real(Bucket, Key, Range)

    s3.get_object = flaky
    status, _, data = api(server, "/api/jobs")
    jobs = {j["id"]: j for j in data["jobs"]}
    assert status == 200 and "error" not in jobs[J1] and jobs[J1]["last_line"] == "one"
    assert jobs[J2]["error"] == "Couldn't read from S3 (SlowDown)."


def test_a_failing_job_keeps_its_last_good_read(s3):
    finished_job(s3, J1, "0", log="one\n")
    data = office.OfficeData(s3, BUCKET, DEV)
    good = data.jobs()["jobs"][0]
    data._cache = None
    data._finished.clear()
    real = s3.get_object
    s3.get_object = lambda **kw: (_ for _ in ()).throw(ClientError({"Error": {"Code": "SlowDown"}}, "GetObject"))
    bad = data.jobs()["jobs"][0]
    s3.get_object = real
    assert bad["error"] and bad["last_line"] == good["last_line"] == "one"


def test_security_headers_on_every_response(server):
    for path, headers in (("/?token=tok", {}), ("/api/jobs", {"X-Kr-Token": "tok"}), ("/api/jobs", {}),
                          ("/static/office.js", {}), ("/nope", {})):
        _, got, _ = call(server, path, headers)
        csp = got["Content-Security-Policy"]
        assert "unsafe-inline" not in csp, path
        if path.startswith("/?"):
            assert re.search(r"script-src 'nonce-([\w-]+)'; style-src 'nonce-\1'", csp), path
        else:
            assert "script-src 'none'; style-src 'none'" in csp, path
        assert got["X-Frame-Options"] == "DENY" and got["Cross-Origin-Resource-Policy"] == "same-origin"


def test_index_gets_the_token_and_a_matching_fresh_nonce(server):
    pair = call(server, "/?token=tok")[1]["Set-Cookie"].split(";")[0]
    seen = set()
    for headers, path in (({}, "/?token=tok"), ({"Cookie": pair}, "/")):  # a cookie-only load must carry the token too
        _, got, body = call(server, path, headers)
        text = body.decode()
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", got["Content-Security-Policy"]).group(1)
        assert f'<script nonce="{nonce}" src="/static/office.js">' in text and 'name="kr-token" content="tok"' in text
        assert "__KR_TOKEN__" not in text and "__KR_NONCE__" not in text
        seen.add(nonce)
    assert len(seen) == 2


def test_the_listener_does_not_share_its_port_on_windows(s3):
    # Binding a port that is in use must fail. With SO_REUSEADDR on Windows the second bind would succeed.
    first = office.make_server(s3, BUCKET, DEV)
    try:
        port = first.server_address[1]
        with pytest.raises(office.KrError, match=f"Can't listen on 127.0.0.1:{port}"):
            office.make_server(s3, BUCKET, DEV, port=port)
    finally:
        first.server_close()


def test_reload_works_from_the_page_cookie_after_the_token_leaves_the_url(server):
    _, headers, _ = call(server, "/?token=tok")
    cookie = headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    pair = cookie.split(";")[0]
    assert call(server, "/", {"Cookie": pair})[0] == 200
    assert call(server, "/", {"Cookie": pair.split("=")[0] + "=wrong"})[0] == 403
    assert call(server, "/")[0] == 403
    assert call(server, "/api/jobs", {"Cookie": pair})[0] == 403  # the API still needs the header


@pytest.mark.parametrize("role,text", [
    ("dev", "Show a preview of the page"), ("dev", "Write an explanation of the cache"),
    ("dev", "Fix the planetary map"), ("dev", "Update the surveyor tool"),
    ("board", "Please review it"), ("board", "Audit the code."), ("board", "Be the judge, then critique"),
    ("ceo", "Planning the work"), ("ceo", "Orchestration and integration"), ("ceo", "coordinate the team"),
    ("qa", "Run a smoke test"), ("research", "Investigate and survey"),
])
def test_infer_role_uses_word_boundaries(role, text):
    assert office.infer_role(text, "run") == role, text


def fresh_exit_code(s3, job, age):
    s3.modified[key(job, "exit_code")] = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age)


def test_log_is_not_done_until_the_synced_log_has_settled(server, s3):
    finished_job(s3, J1, "0", log="abc\n")
    fresh_exit_code(s3, J1, 1)
    assert api(server, f"/api/jobs/{J1}/log?offset=0")[2]["done"] is False
    fresh_exit_code(s3, J1, 60)
    assert api(server, f"/api/jobs/{J1}/log?offset=0")[2]["done"] is True


def test_a_just_finished_job_is_not_cached_until_the_log_settles(s3):
    finished_job(s3, J1, "0", log="one\n")
    s3.put(J1, "result.json", '{"status": "clean"}')  # a job without one is not cached yet
    fresh_exit_code(s3, J1, 1)
    data = office.OfficeData(s3, BUCKET, DEV, clock=lambda: 0.0)
    assert data._load_jobs()["jobs"][0]["last_line"] == "one"
    s3.put(J1, "output.log", "one\ntwo\n")
    assert data._load_jobs()["jobs"][0]["last_line"] == "two"
    fresh_exit_code(s3, J1, 60)
    data._meta.clear()
    data._load_jobs()
    s3.put(J1, "output.log", "one\ntwo\nthree\n")
    assert data._load_jobs()["jobs"][0]["last_line"] == "two"  # settled, so cached


def test_complete_utf8_keeps_an_invalid_final_byte():
    assert office._complete_utf8(b"ab\xff") == b"ab\xff"
    assert office._complete_utf8(b"ab\xc0") == b"ab\xc0"
    assert office._complete_utf8("é".encode()[:1]) == b""
    assert office._complete_utf8(b"a\xe2\x82") == b"a"


def test_one_unexpected_error_does_not_fail_the_job_list(s3, monkeypatch):
    finished_job(s3, J1, "0")
    finished_job(s3, J2, "0")
    real = office.read_job

    def flaky(s3_, bucket, prefix, now, meta=None):
        if J1 in prefix:
            raise TypeError("odd spec")
        return real(s3_, bucket, prefix, now, meta)

    monkeypatch.setattr(office, "read_job", flaky)
    jobs = {j["id"]: j for j in office.OfficeData(s3, BUCKET, DEV).jobs()["jobs"]}
    assert "error" in jobs[J1] and "error" not in jobs[J2]


def test_head_options_and_trace_are_refused_with_json(server):
    for method in ("HEAD", "OPTIONS", "TRACE"):
        assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, method=method)[0] == 405


def test_tail_keeps_a_whole_first_line_and_splits_only_on_newlines():
    assert office._tail_lines(b"\nwhole\nnext\n", 100) == ["whole", "next"]  # the byte before the window is "\n"
    assert office._tail_lines(b"x cut\nfull\n", 100) == ["full"]
    assert office._tail_lines(b"cut only", 100) == []
    assert office._tail_lines("a\u2028b\x0cc\n".encode(), 0) == ["a\u2028b\x0cc"]


def test_a_log_window_starting_on_a_line_boundary_keeps_that_line(server, s3):
    log = "x" * 100 + "\n" + "y" * (office.TAIL_BYTES - 6) + "\nlast\n"  # the window (+1 byte) starts at a "\n"
    assert len(log) - office.TAIL_BYTES == 101
    finished_job(s3, J1, "0", log=log)
    first = api(server, "/api/jobs")[2]["jobs"][0]
    assert first["last_line"] == "last"
    lines = office._tail_lines(log.encode()[-(office.TAIL_BYTES + 1):], 1)
    assert lines[0] == "y" * (office.TAIL_BYTES - 6)


def test_static_types_do_not_come_from_the_os_registry(server, monkeypatch):
    import mimetypes
    monkeypatch.setattr(mimetypes, "guess_type", lambda name: ("text/plain", None))
    status, headers, _ = call(server, "/static/office.js")
    assert status == 200 and headers["Content-Type"] == "application/javascript; charset=utf-8"


def test_the_log_offset_follows_a_log_that_shrank(server, s3):
    s3.put(J1, "output.log", "short\n")
    assert api(server, f"/api/jobs/{J1}/log?offset=5000")[2]["offset"] == 6


def test_the_log_head_is_kept_while_the_spec_is_not_synced(s3):
    s3.put(J1, "output.log", "x" * 20000)
    data = office.OfficeData(s3, BUCKET, DEV)
    data.jobs()
    data._cache = None
    s3.gets.clear()
    data.jobs()
    assert [r for k, r in s3.gets if k.endswith("output.log") and r == "bytes=0-8191"] == []


def test_a_failed_listing_is_not_retried_by_every_request(s3):
    now = [100.0]
    srv = office.make_server(s3, BUCKET, DEV, token="tok")
    srv.data.clock = lambda: now[0]
    try:
        s3.error = ClientError({"Error": {"Code": "SlowDown"}}, "ListObjectsV2")
        calls = []
        real = srv.data._load_jobs
        srv.data._load_jobs = lambda: calls.append(1) or real()
        for _ in range(3):
            with pytest.raises(ClientError):
                srv.data.jobs()
        assert len(calls) == 1
        s3.error = None
        now[0] += 3.1
        assert srv.data.jobs()["jobs"] == [] and len(calls) == 2
    finally:
        srv.server_close()


# ------------------------------------------------------------------ live log tail, result.json, timing, batch, limit


def put_live(s3, job, tail, size=None):
    """What kr-remote puts every 60 s: the last bytes of the log and the log's full size as metadata."""
    body = tail.encode() if isinstance(tail, str) else tail
    s3.objects[key(job, "log-tail-live")] = body
    s3.metadata[key(job, "log-tail-live")] = {"log-size": str(len(body) if size is None else size)}


def running_job(s3, job, log="old line\n", spec=None):
    import time as _time
    s3.put(job, "spec.json", json.dumps(spec or {"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r"}}))
    s3.put(job, "started_at", "2026-12-03T22:57:37Z")
    s3.put(job, "heartbeat-live", str(int(_time.time())))
    s3.put(job, "output.log", log)


def test_live_tail_gives_a_running_job_its_activity_while_the_mounted_log_is_stale(server, s3):
    running_job(s3, J1)
    put_live(s3, J1, "old line\n[tool] Read a\n[tool] Sub-agent: check\n", size=5000)
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["activity"] == "subagent" and job["subagents"] == 1
    assert job["last_line"] == "[tool] Sub-agent: check"


def test_live_tail_is_ignored_when_the_mounted_log_is_as_long(server, s3):
    running_job(s3, J1, log="[tool] Read a\n")
    put_live(s3, J1, "[tool] Read a\n")  # the same log: nothing to gain
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["activity"] == "tool"


def test_unchanged_live_tail_costs_a_304_not_a_download(s3):
    import time as _time
    running_job(s3, J1)
    put_live(s3, J1, "x\n[tool] Read a\n", size=900)
    prefix = f"agents/users/{DEV}/jobs/{J1}/"
    meta = office.read_meta(s3, BUCKET, prefix)
    first = office.read_job(s3, BUCKET, prefix, _time.time(), meta)
    second = office.read_job(s3, BUCKET, prefix, _time.time(), meta)
    assert s3.not_modified == 1 and first["activity"] == second["activity"] == "tool"


def test_a_live_tail_that_cannot_be_read_never_breaks_the_job(server, s3):
    running_job(s3, J1, log="[tool] Read a\n")
    s3.key_errors[key(J1, "log-tail-live")] = ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert "error" not in job and job["activity"] == "tool"


def test_log_view_serves_the_live_tail_without_rewinding_the_offset(server, s3):
    running_job(s3, J1, log="0123456789")  # the mounted copy: 10 bytes, long out of date
    tail = "".join(f"line {i:02d}\n" for i in range(10))  # 80 bytes
    put_live(s3, J1, tail, size=80)
    first = api(server, f"/api/jobs/{J1}/log?offset=-1")[2]
    assert first["live"] is True and first["text"] == tail and first["offset"] == 80 and first["done"] is False
    middle = api(server, f"/api/jobs/{J1}/log?offset=40")[2]
    assert middle["text"] == tail[40:] and middle["offset"] == 80
    caught_up = api(server, f"/api/jobs/{J1}/log?offset=80")[2]
    assert caught_up["text"] == "" and caught_up["offset"] == 80  # the offset stays ahead of the old object's size


def test_log_view_says_so_when_more_than_the_tail_was_written_between_reads(server, s3):
    running_job(s3, J1, log="short")
    put_live(s3, J1, "tail\n", size=1000)
    got = api(server, f"/api/jobs/{J1}/log?offset=100")[2]
    assert "output skipped" in got["text"] and got["text"].endswith("tail\n") and got["offset"] == 1000


def test_log_view_reads_the_mounted_log_when_it_is_ahead_or_the_job_ended_long_ago(server, s3):
    import time as _time
    running_job(s3, J1, log="a" * 200)
    put_live(s3, J1, "b" * 50, size=100)  # shorter than the mounted log: not used
    assert api(server, f"/api/jobs/{J1}/log?offset=-1")[2]["text"] == "a" * 200
    finished_job(s3, J2, log="c" * 20)
    s3.modified[key(J2, "exit_code")] = datetime.datetime.fromtimestamp(_time.time() - 3600, datetime.timezone.utc)
    put_live(s3, J2, "d" * 50, size=500)  # an hour after the end the mounted log is the truth
    got = api(server, f"/api/jobs/{J2}/log?offset=-1")[2]
    assert got["text"] == "c" * 20 and "live" not in got


def test_log_view_stays_in_step_with_a_live_tail_that_just_ended(server, s3):
    import time as _time
    finished_job(s3, J1, log="stale\n")
    s3.modified[key(J1, "exit_code")] = datetime.datetime.fromtimestamp(_time.time() - 60, datetime.timezone.utc)
    put_live(s3, J1, "the whole log, longer than the stale one\n")
    got = api(server, f"/api/jobs/{J1}/log?offset=-1")[2]
    assert got["live"] is True and got["done"] is False  # done only once the mounted copy has caught up


RESULT_SPEC = {"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r", "fork": "https://github.com/me/r.git"}}


def put_result(s3, job, **fields):
    s3.put(job, "result.json", json.dumps(fields))


def test_result_json_names_the_branch_when_the_log_does_not(server, s3):
    finished_job(s3, J1, "5", spec=RESULT_SPEC, log="nothing about a branch\n")
    put_result(s3, J1, status="preserved", branch="agent/fix-wip", head_branch="agent/fix", began_at=1000, ended_at=1300)
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["branch"] == "agent/fix-wip" and job["branch_source"] == "result"
    assert job["links"]["compare"] == "https://github.com/me/r/compare/agent/fix-wip"
    assert job["result"]["status"] == "preserved" and job["result"]["ended_at"] == 1300


def test_a_clean_result_gives_the_agent_branch_but_only_an_agent_branch(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="x\n")
    put_result(s3, J1, status="clean", head_branch="agent/done")
    finished_job(s3, J2, "0", spec=RESULT_SPEC, log="x\n")
    put_result(s3, J2, status="clean", head_branch="main")
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert jobs[J1]["branch"] == "agent/done" and jobs[J2]["branch"] is None
    assert jobs[J1]["links"]["pr"] is None  # a compare link is offered, never a made-up pull request


def test_result_json_wins_over_the_branch_in_the_log(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="refs/heads/agent/from-log\n")
    put_result(s3, J1, status="preserved", branch="agent/other")
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["branch"] == "agent/other" and job["branch_source"] == "result"


def test_the_log_branch_is_used_without_a_result_and_dropped_after_a_failed_push(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="refs/heads/agent/from-log\n")
    finished_job(s3, J2, "5", spec=RESULT_SPEC, log="! [rejected] refs/heads/agent/not-pushed\n")
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert jobs[J1]["branch"] == "agent/from-log" and jobs[J1]["branch_source"] == "log"
    assert jobs[J2]["branch"] is None


def test_result_json_head_branch_is_ignored_for_a_failed_save(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="x\n")
    put_result(s3, J1, status="failed", head_branch="agent/never-pushed")
    assert api(server, "/api/jobs")[2]["jobs"][0]["branch"] is None
    finished_job(s3, J2, "0", spec=RESULT_SPEC, log="x\n")
    put_result(s3, J2, status="skipped", head_branch="agent/pushed")
    jobs = {j["id"]: j for j in office.OfficeData(s3, BUCKET, DEV).jobs()["jobs"]}
    assert jobs[J2]["branch"] == "agent/pushed"


def test_result_json_with_odd_content_is_cleaned_or_ignored(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="x\n")
    put_result(s3, J1, status="weird", branch="not a branch!", head_branch=["x"], reason="r" * 1000, ended_at=True)
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["result"] == {"usage": None, "status": None, "branch": None, "head_branch": None, "reason": "r" * office.RESULT_TEXT_CHARS,
                             "began_at": None, "ended_at": None, "diff": None}
    s3.put(J1, "result.json", "[1, 2")
    office_data = office.OfficeData(s3, BUCKET, DEV)
    assert office_data.jobs()["jobs"][0]["result"] is None


@pytest.mark.parametrize("field", ["ended_at", "began_at"])
@pytest.mark.parametrize("number", ["Infinity", "-Infinity", "NaN", "1e400"])
def test_a_non_finite_number_in_result_json_is_not_an_s3_error(server, s3, number, field):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="x\n")
    s3.put(J1, "result.json", f'{{"status": "clean", "{field}": {number}}}')
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["state"] == "finished" and "error" not in job
    assert job["result"]["status"] == "clean" and job["result"][field] is None


def test_a_job_whose_result_json_has_not_arrived_is_not_cached_yet(s3):
    finished_job(s3, J1, "0", log="x\n")
    data = office.OfficeData(s3, BUCKET, DEV, clock=lambda: 0.0)
    assert data._load_jobs()["jobs"][0]["result"] is None
    assert data._finished == {}  # looked for again at the next poll
    put_result(s3, J1, status="clean", ended_at=1_800_000_000)
    assert data._load_jobs()["jobs"][0]["result"]["status"] == "clean"
    assert J1 in data._finished


def test_a_missing_result_json_is_looked_for_only_a_few_times(s3):
    import time as _time
    finished_job(s3, J1, "0")
    prefix = f"agents/users/{DEV}/jobs/{J1}/"
    meta = office.read_meta(s3, BUCKET, prefix)
    meta["exit_at"] = None  # end time unknown: only the cap on tries applies
    for _ in range(office.RESULT_MAX_TRIES + 5):
        office.read_job(s3, BUCKET, prefix, _time.time(), meta)
    assert meta["result_gone"] is True
    assert sum(1 for k, _ in s3.gets if k.endswith("result.json")) == office.RESULT_MAX_TRIES


def test_a_missing_result_json_is_looked_for_by_time_not_by_polls(s3):
    finished_job(s3, J1, "0")
    prefix = f"agents/users/{DEV}/jobs/{J1}/"
    meta = office.read_meta(s3, BUCKET, prefix)
    meta["exit_at"] = 1000.0
    for poll in range(office.RESULT_MAX_TRIES * 2):  # a poll every 5 s: far more tries than the old cap of 12
        assert office.read_result(s3, BUCKET, prefix, meta, 1000.0 + poll) is None
    assert "result_gone" not in meta
    put_result(s3, J1, status="clean", ended_at=1_800_000_000)
    assert office.read_result(s3, BUCKET, prefix, meta, 1000.0 + 300)["status"] == "clean"
    meta2 = {"exit_at": 1000.0}
    s3.objects.pop(key(J1, "result.json"))
    office.read_result(s3, BUCKET, prefix, meta2, 1000.0 + office.RESULT_RETRY_SECONDS + 1)
    assert meta2["result_gone"] is True


def test_log_reads_output_final_log_when_the_mount_copy_is_short(s3):
    finished_job(s3, J1, "0", log="abc\n")
    s3.put(J1, "output-final.log", "abc\nlast lines\n")
    data = office.OfficeData(s3, BUCKET, DEV)
    first = data.log(J1, 0)
    assert first["text"] == "abc\nlast lines\n" and first["done"] is True
    assert first["offset"] == len("abc\nlast lines\n")
    tail = data.log(J1, -1)
    assert tail["text"].endswith("last lines\n") and tail["done"] is True


def test_elapsed_time_comes_from_result_json_then_from_the_last_heartbeat(server, s3):
    finished_job(s3, J1, "0")
    start = office._started_epoch("2026-12-03T22:57:37Z")
    put_result(s3, J1, status="clean", ended_at=start + 125)
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["elapsed"] == 125 and job["elapsed_approx"] is False and job["beat_age"] is None


def test_elapsed_of_a_running_job_and_its_heartbeat_age(server, s3):
    running_job(s3, J1)
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["state"] == "running" and job["elapsed"] > 0 and 0 <= job["beat_age"] <= 5


def test_elapsed_without_a_result_is_marked_approximate(s3):
    import time as _time
    running_job(s3, J1)
    prefix = f"agents/users/{DEV}/jobs/{J1}/"
    meta = office.read_meta(s3, BUCKET, prefix)
    office.read_job(s3, BUCKET, prefix, _time.time(), meta)  # seen running: the heartbeat is remembered
    s3.put(J1, "exit_code", "0")
    done = office.read_job(s3, BUCKET, prefix, _time.time(), meta)
    assert done["state"] == "finished" and done["elapsed_approx"] is True and done["elapsed"] is not None


def test_started_epoch_parses_only_the_runtime_format():
    assert office._started_epoch("2026-12-03T22:57:37Z") == 1796338657
    assert office._started_epoch("") is None and office._started_epoch("yesterday") is None


def test_batch_label_is_passed_on_only_when_it_is_plain_text(server, s3):
    finished_job(s3, J1, spec={"mode": "run", "prompt": "p", "batch": "fan 4a1b2c"})
    finished_job(s3, J2, spec={"mode": "run", "prompt": "p", "batch": "<img src=x>"})
    finished_job(s3, J3, spec={"mode": "run", "prompt": "p", "batch": 7})
    batches = {j["id"]: j["batch"] for j in api(server, "/api/jobs")[2]["jobs"]}
    assert batches == {J1: "fan 4a1b2c", J2: None, J3: None}


def test_limit_sets_how_many_jobs_are_listed_and_is_checked(s3):
    for n in range(5):
        finished_job(s3, f"j20261203-22000{n}-00{n}{n}ab")
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok", limit=2)
    try:
        assert len(srv.data.jobs()["jobs"]) == 2
    finally:
        srv.server_close()
    for bad in (0, -1, office.MAX_JOBS_LIMIT + 1):
        with pytest.raises(office.KrError, match="--limit"):
            office.make_server(s3, BUCKET, DEV, port=0, limit=bad)


def test_the_page_scripts_are_served_fresh_with_the_right_type(server):
    for name in ("office.js", "demo.js"):
        status, headers, body = call(server, f"/static/{name}")
        assert status == 200 and headers["Content-Type"].startswith("application/javascript")
        assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff" and body
    assert call(server, "/static/office.js", host="evil.example:80")[0] == 403


# ------------------------------------------------------------------ details, diffstat, sessions, login hint


def test_classify_keeps_the_last_block_the_sub_agent_names_and_the_last_error():
    info = office.classify(lines("[tool] Sub-agent: explore the code", "kr-guard BLOCKED: git push to main is not allowed",
                                 "[tool] Sub-agent: write tests", "[tool] Sub-agent: explore the code",
                                 "error: could not push", "kr-guard BLOCKED: workflow edits are not allowed", "ok"))
    assert info["blocked_last"] == "workflow edits are not allowed" and info["blocked"] == 2
    assert info["subagent_names"] == ["explore the code", "write tests"]  # each name once, in order of first use
    assert info["error_line"] == "error: could not push"
    quiet = office.classify(lines("hello"))
    assert quiet["blocked_last"] is None and quiet["subagent_names"] == [] and quiet["error_line"] is None


def test_classify_names_at_most_five_sub_agents():
    info = office.classify(lines(*[f"[tool] Sub-agent: job {n}" for n in range(9)]))
    assert info["subagent_names"] == [f"job {n}" for n in range(4, 9)] and info["subagents"] == 9


@pytest.mark.parametrize("line, expected", [
    ("=== 2 failed, 41 passed in 3.2s ===", {"passed": 41, "failed": 2}),
    ("3037 passed, 2 skipped in 198.42s (0:03:18)", {"passed": 3037, "failed": 0}),
    ("Tests:       1 failed, 5 passed, 6 total", {"passed": 5, "failed": 1}),
    ("1 failed, 2 errors, 7 passed in 1s", {"passed": 7, "failed": 3}),
    ("I made 3 passed jokes", None),
    ("no numbers here", None),
])
def test_test_summary_reads_pytest_and_jest_lines(line, expected):
    assert office.classify(lines("start", line, "done"))["tests"] == expected


def test_the_last_test_summary_wins_and_a_missing_one_is_none():
    got = office.classify(lines("=== 5 failed in 1s ===", "work", "=== 9 passed in 2s ==="))["tests"]
    assert got == {"passed": 9, "failed": 0}
    assert office.classify(lines("nothing"))["tests"] is None


def test_diffstat_and_the_tests_reach_the_job(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log="work\n=== 1 failed, 4 passed in 2s ===\nerror: lint failed\n")
    put_result(s3, J1, status="clean", head_branch="agent/x",
               diff={"files": 5, "added": 120, "deleted": 30, "commits": 3, "subject": "feat: " + "s" * 300})
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["result"]["diff"] == {"files": 5, "added": 120, "deleted": 30, "commits": 3,
                                     "subject": ("feat: " + "s" * 300)[:120]}
    assert job["tests"] == {"passed": 4, "failed": 1} and job["error_line"] == "error: lint failed"


def test_odd_diffstat_values_are_cleaned(server, s3):
    finished_job(s3, J1, "0")
    put_result(s3, J1, status="clean", diff={"files": "many", "added": -4, "deleted": True, "commits": 10 ** 12, "subject": None})
    finished_job(s3, J2, "0")
    put_result(s3, J2, status="clean", diff="not a dict")
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert jobs[J1]["result"]["diff"] == {"files": 0, "added": 0, "deleted": 0, "commits": 0, "subject": ""}
    assert jobs[J2]["result"]["diff"] is None

def test_model_base_and_resumed_job_are_passed_on_only_when_they_look_right(server, s3):
    finished_job(s3, J1, spec={"mode": "resume", "prompt": "p", "model": "claude-sonnet-4-5", "base": "agent/base",
                               "resume_job": J2})
    finished_job(s3, J2, spec={"mode": "run", "prompt": "p", "model": "<b>x</b>", "base": "bad branch!", "resume_job": "../x"})
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert (jobs[J1]["model"], jobs[J1]["base"], jobs[J1]["resume_of"]) == ("claude-sonnet-4-5", "agent/base", J2)
    assert (jobs[J2]["model"], jobs[J2]["base"], jobs[J2]["resume_of"]) == (None, None, None)


def sessions_server(s3, sessions):
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok", sessions=sessions)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    return srv, thread


def test_session_endpoint_needs_the_token_and_hands_back_what_the_function_says(s3):
    rows = {"sessions": [{"id": "s" * 40, "probably_alive": True, "idle_seconds": 700}], "idle_timeout": 3600}
    srv, thread = sessions_server(s3, lambda: rows)
    try:
        assert call(srv, "/api/session")[0] == 403
        status, headers, data = api(srv, "/api/session")
        assert status == 200 and data == rows and headers["Cache-Control"] == "no-store"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)



def test_session_endpoint_is_empty_without_a_source_or_when_the_source_fails(s3, server):
    assert api(server, "/api/session")[2] == {"sessions": []}

    def broken():
        raise RuntimeError("state.json is locked")

    for source in (broken, lambda: "not a dict"):
        srv, thread = sessions_server(s3, source)
        try:
            assert api(srv, "/api/session")[2] == {"sessions": []}
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(5)


def test_cmd_office_gives_the_server_a_reader_of_the_local_session_record(monkeypatch):
    import time as _time

    from nightshift import commands as c
    from nightshift.config import SessionRecord, State

    now = _time.time()
    state = State(session="sess-" + "a" * 40, sessions=[SessionRecord("sess-" + "a" * 40, now - 900, now - 700)])
    monkeypatch.setattr(c.State, "load", classmethod(lambda cls: state))
    seen = {}
    monkeypatch.setattr(office, "run_office", lambda *a, **k: seen.update(args=a, kwargs=k) or 0)

    class Cfg:
        bucket, developer, profile, idle_timeout = BUCKET, DEV, "dev", 3600

    class Ctx:
        cfg = Cfg()

        def s3(self):
            return "s3"

    monkeypatch.setattr(c, "_local_repo_slugs", lambda: ["me/repo"])
    assert c.cmd_office(Ctx(), 0, False, 12) == 0
    assert seen["args"][-1] == 12 and seen["kwargs"]["profile"] == "dev"
    info = seen["kwargs"]["sessions"]()
    assert info["idle_timeout"] == 3600
    (row,) = info["sessions"]
    assert row["probably_alive"] is True and 600 < row["idle_seconds"] < 800 and row["current"] is True
    state._unreadable = True
    assert seen["kwargs"]["sessions"]() == {"sessions": [], "idle_timeout": 3600,
                                            "trusted_repos": ["me/repo"]}


def test_an_expired_login_gets_the_command_that_fixes_it_not_a_bare_status(s3):
    from botocore.exceptions import SSOTokenLoadError
    s3.error = SSOTokenLoadError(error_msg="The SSO session has expired")
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok", profile="dev")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        status, _, data = api(srv, "/api/jobs")
        assert status == 502 and "aws sso login --profile dev" in data["error"]
        s3.error = ClientError({"Error": {"Code": "AccessDenied"}}, "ListObjectsV2")
        srv.data._failure = None
        status, _, data = api(srv, "/api/jobs")
        assert status == 502 and data["error"] == "Couldn't read from S3 (AccessDenied)."
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)

# ------------------------------------------------------------------ stale jobs, test counts, S3 clock, S3 failures


def test_test_summary_ignores_lint_and_type_checker_lines():
    summary = office._test_summary
    assert summary(["Found 3 errors in 2 files (checked 9 source files)"]) is None
    assert summary(["12 errors in 1 file", "3 errors generated."]) is None
    assert summary(["=== 2 failed, 41 passed in 3.2s ===", "Found 3 errors in 2 files"]) == {"passed": 41, "failed": 2}
    assert summary(["Tests: 1 failed, 4 passed, 5 total"]) == {"passed": 4, "failed": 1}
    assert summary(["=========== 2 errors in 0.31s ==========="]) == {"passed": 0, "failed": 2}


def stale_job(s3, job, beat_age=1000, spec=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    s3.put(job, "spec.json", json.dumps(spec or {"mode": "run", "prompt": "p"}))
    s3.put(job, "started_at", (now - datetime.timedelta(seconds=beat_age + 600)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    s3.put(job, "heartbeat-live", str(int(now.timestamp()) - beat_age))
    s3.put(job, "output.log", "x\n")


def test_a_stale_job_stops_its_clock_at_the_last_heartbeat(s3):
    stale_job(s3, J1, beat_age=1000)
    job = office.OfficeData(s3, BUCKET, DEV).jobs()["jobs"][0]
    assert job["state"] == "stale" and job["elapsed_approx"] is True
    assert 595 <= job["elapsed"] <= 605  # started 1600 s ago, last seen alive 1000 s ago
    assert 995 <= job["beat_age"] <= 1005


def test_a_running_job_keeps_a_live_clock(s3):
    stale_job(s3, J1, beat_age=10)
    job = office.OfficeData(s3, BUCKET, DEV).jobs()["jobs"][0]
    assert job["state"] == "running" and job["elapsed_approx"] is False and 605 <= job["elapsed"] <= 615


def test_beat_age_uses_s3_time_not_this_machines_clock(s3):
    server_now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)  # a laptop clock 3 h behind
    s3.put(J1, "spec.json", "{}")
    s3.put(J1, "heartbeat-live", str(int(server_now.timestamp()) - 20))
    s3.modified[key(J1, "heartbeat-live")] = server_now - datetime.timedelta(seconds=20)
    s3.server_now = server_now
    job = office.OfficeData(s3, BUCKET, DEV).jobs()["jobs"][0]
    assert job["state"] == "running" and 19 <= job["beat_age"] <= 22
    s3.modified[key(J1, "heartbeat-live")] = server_now - datetime.timedelta(seconds=200)
    job = office.OfficeData(s3, BUCKET, DEV, clock=iter(range(0, 1000, 100)).__next__).jobs()["jobs"][0]
    assert job["state"] == "stale" and 199 <= job["beat_age"] <= 202


def test_a_long_stale_job_is_not_read_again_on_every_poll(s3):
    stale_job(s3, J1, beat_age=2000)
    now = [0.0]
    data = office.OfficeData(s3, BUCKET, DEV, clock=lambda: now[0])
    data._load_jobs()
    reads = len(s3.gets)
    now[0] = 10.0
    job = data._load_jobs()["jobs"][0]
    assert len(s3.gets) == reads  # served from the cache
    assert 2005 <= job["beat_age"] <= 2015  # and its age still grows
    now[0] = office.FINISHED_CACHE_SECONDS + 1
    data._load_jobs()
    assert len(s3.gets) > reads


def test_a_recently_stale_job_is_read_on_every_poll(s3):
    stale_job(s3, J1, beat_age=120)
    data = office.OfficeData(s3, BUCKET, DEV, clock=lambda: 0.0)
    data._load_jobs()
    reads = len(s3.gets)
    data._load_jobs()
    assert len(s3.gets) > reads


def test_an_old_finished_job_keeps_its_cache_until_it_leaves_the_list(s3):
    finished_job(s3, J1, "0", log="one\n")
    put_result(s3, J1, status="clean")
    s3.modified[key(J1, "exit_code")] = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        seconds=office.LIVE_GRACE_SECONDS + 60)
    now = [0.0]
    data = office.OfficeData(s3, BUCKET, DEV, clock=lambda: now[0])
    data._load_jobs()
    reads = len(s3.gets)
    now[0] = office.FINISHED_CACHE_SECONDS * 50
    data._load_jobs()
    assert len(s3.gets) == reads


def test_a_failed_log_tail_read_does_not_hide_the_job(server, s3):
    from botocore.exceptions import EndpointConnectionError
    finished_job(s3, J1, "0")
    s3.put(J2, "spec.json", "{}")
    s3.put(J2, "output.log", "x\n")
    s3.key_errors[key(J2, "log-tail-live")] = EndpointConnectionError(endpoint_url="https://s3")
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert "error" not in jobs[J2] and jobs[J1]["state"] == "finished"


def test_a_not_modified_reply_without_a_cached_tail_is_no_tail(s3):
    put_live(s3, J1, "tail\n")
    cache = {"etag": '"x"'}  # an ETag but no body: a 304 cannot be served
    s3.get_object = lambda **kw: (_ for _ in ()).throw(ClientError({"Error": {"Code": "304"}}, "GetObject"))
    assert office.read_live_tail(s3, BUCKET, key(J1, "log-tail-live"), cache) is None


def test_the_log_size_probe_of_a_vanished_log_is_empty(s3):
    s3.put(J1, "output.log", "abc")
    real = s3.get_object

    def vanishing(Bucket, Key, Range=None, IfNoneMatch=None):
        if Range == "bytes=-1":
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return real(Bucket=Bucket, Key=Key, Range=Range, IfNoneMatch=IfNoneMatch)

    s3.get_object = vanishing
    assert office._ranged(s3, BUCKET, key(J1, "output.log"), "bytes=10-20") == (b"", 0, 0)


def test_the_log_route_reports_access_denied_and_an_expired_login(server, s3):
    finished_job(s3, J1, "0")
    s3.key_errors[key(J1, "exit_code")] = ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
    status, _, data = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert status == 502 and data == {"error": "Couldn't read from S3 (AccessDenied)."}
    s3.key_errors[key(J1, "exit_code")] = ClientError({"Error": {"Code": "ExpiredToken"}}, "GetObject")
    status, _, data = api(server, f"/api/jobs/{J1}/log?offset=0")
    assert status == 502 and "aws sso login --profile" in data["error"]

# ------------------------------------------------------------------ security: links, text, HTTP surface


@pytest.mark.parametrize("tail", ["compare/../../../attacker/payload", "compare/%2e%2e/%2E%2e/x/y", "pull/new/x/../../../../a/p",
                                  "compare/./x"])
def test_links_with_dot_segments_are_dropped(tail):
    text = f"see https://github.com/own/repo/{tail} ok"
    assert office.parse_links(text, {"own/repo"}) == {"compare": None, "pr": None}
    assert office.parse_branch(text, {"own/repo"}) is None


@pytest.mark.parametrize("name", ["agent/../../x/y", "agent/a//b", "agent/%2e%2e/x"])
def test_branch_names_with_dot_segments_are_dropped(name):
    assert office._branch_name(name) is None
    assert office.parse_branch(f"pushed refs/heads/{name}", None) in (None, "agent/a")
    assert office._branch_name("agent/a.b") == "agent/a.b"


def test_clean_text_escapes_bidi_and_controls():
    assert office.clean_text("a\u202eb\u200bc\x1b[0m\r\nd\te") == "a\\u202eb\\u200bc\\u001b[0m\\u000d\nd\te"
    info = office.classify(["[tool] Sub-agent: x\u202ey", "kr-guard BLOCKED: \u2066no"])
    assert "\u202e" not in str(info) and "\u2066" not in str(info)


def test_log_text_and_prompt_have_no_bidi_controls(server, s3):
    finished_job(s3, J1, spec={"mode": "run", "prompt": "Fix \u202eit\nmore", "repo": {"slug": "o/r"}}, log="ok \u202e\u200b\n")
    jobs = api(server, "/api/jobs")[2]["jobs"]
    assert "\u202e" not in jobs[0]["prompt"] and "\u202e" not in jobs[0]["summary"]
    text = api(server, f"/api/jobs/{J1}/log?offset=0")[2]["text"]
    assert "\u202e" not in text and "\\u202e" in text


def test_cross_site_requests_are_refused(server):
    for site in ("cross-site", "same-site"):
        assert call(server, "/api/jobs", {"X-Kr-Token": "tok", "Sec-Fetch-Site": site})[0] == 403
        assert call(server, "/?token=tok", {"Sec-Fetch-Site": site})[0] == 403
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok", "Sec-Fetch-Site": "same-origin"})[0] == 200


def test_static_serves_only_known_types(server):
    assert call(server, "/static/office.js")[0] == 200
    assert call(server, "/static/office.js.map")[0] == 404
    assert call(server, "/static/..%2f..%2fetc%2fpasswd")[0] == 404


def test_responses_carry_isolation_headers(server):
    headers = call(server, "/static/office.js")[1]
    assert headers["Cross-Origin-Opener-Policy"] == "same-origin" and "camera=()" in headers["Permissions-Policy"]


@pytest.mark.parametrize("path", ["/api/jobs", "/api/session", f"/api/jobs/{J1}/log", "/"])
def test_no_token_or_wrong_token_is_403(server, path):
    assert call(server, path)[0] == 403
    assert call(server, path, {"X-Kr-Token": "wrong", "Cookie": "kr_office_1=wrong"})[0] == 403


def test_bad_host_and_methods_are_refused(server):
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, host="evil.example")[0] == 403
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, method="POST")[0] == 405
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, method="OPTIONS")[0] == 405


def test_slow_drip_connection_is_cut_at_the_deadline(server, monkeypatch):
    import socket
    import time
    monkeypatch.setattr(office, "HEADER_DEADLINE_SECONDS", 0.3)
    sock = socket.create_connection(server.server_address, timeout=5)
    try:
        start = time.monotonic()
        data = b"start"
        while time.monotonic() - start < 4:
            try:
                sock.sendall(b"G")
                time.sleep(0.1)
            except OSError:
                break
        assert time.monotonic() - start < 3  # closed by the deadline, not by the 15 s read timeout
    finally:
        sock.close()
    assert data and call(server, "/static/office.js")[0] == 200


def test_full_thread_pool_does_not_block_the_accept_loop(server):
    import time
    for _ in range(office.MAX_REQUEST_THREADS):
        assert server._slots.acquire(blocking=False)
    closed = []
    server.shutdown_request = closed.append
    start = time.monotonic()
    server.process_request("req", ("127.0.0.1", 1))
    assert closed == ["req"] and time.monotonic() - start < 1


def test_exit_code_live_makes_a_job_finished_before_the_mount_exports(s3):
    s3.put(J1, "spec.json", json.dumps({"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r"}}))
    s3.put(J1, "started_at", "2026-12-03T22:57:37Z")
    s3.put(J1, "heartbeat-live", str(int(_time.time()) - 3600))  # an old beat would read as stale
    s3.put(J1, "exit_code-live", "3")
    job = office.read_job(s3, BUCKET, f"agents/users/{DEV}/jobs/{J1}/", _time.time())
    assert job["state"] == "finished" and job["exit_code"] == 3


def test_mounted_exit_code_still_works_without_the_live_object(s3):
    finished_job(s3, J1, "0")
    job = office.read_job(s3, BUCKET, f"agents/users/{DEV}/jobs/{J1}/", _time.time())
    assert job["state"] == "finished" and job["exit_code"] == 0


def test_live_exit_code_wins_over_the_mounted_file(s3):
    finished_job(s3, J1, "0")
    s3.put(J1, "exit_code-live", "143")
    assert office._exit_code_object(s3, BUCKET, f"agents/users/{DEV}/jobs/{J1}/exit_code")[0] == "143"


# ------------------------------------------------------------------ performance round 2


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_listing_is_full_at_first_then_windowed_and_full_again_each_hour(s3):
    import time as _time
    recent = _time.strftime("j%Y%m%d-%H%M%S-abcd", _time.gmtime())
    for n in range(5):
        finished_job(s3, f"j20200101-0000{n:02d}-abcd", "0")  # old folders: outside the window
    finished_job(s3, recent, "0")
    clock = Clock()
    data = office.OfficeData(s3, BUCKET, DEV, clock=clock)
    first = data._load_jobs()
    assert s3.listings == [""] and first["total"] == 6
    newer = _time.strftime("j%Y%m%d-%H%M%S-beef", _time.gmtime(_time.time() + 5))
    finished_job(s3, newer, "0")
    clock.now += 100
    second = data._load_jobs()
    assert s3.listings[-1].startswith(f"agents/users/{DEV}/jobs/j20") and s3.listings[-1] != ""
    assert second["total"] == 7 and newer in [j["id"] for j in second["jobs"]]  # old ones still counted
    assert len(second["jobs"]) == 7
    clock.now += office.FULL_LIST_SECONDS
    data._load_jobs()
    assert s3.listings[-1] == ""


def test_jobs_cache_is_longer_while_nothing_runs_and_refresh_skips_it(s3):
    finished_job(s3, J1, "0")
    clock = Clock()
    data = office.OfficeData(s3, BUCKET, DEV, clock=clock)
    first = data.jobs()
    clock.now += 10
    assert data.jobs() is first  # idle: 20 s
    assert data.jobs(fresh=True) is not first
    clock.now += 25
    assert data.jobs() is not first
    running_job(s3, J2)
    data = office.OfficeData(s3, BUCKET, DEV, clock=clock)
    first = data.jobs()
    clock.now += 6
    assert data.jobs() is not first  # a job runs: 5 s


def test_jobs_answer_304_to_a_matching_etag_and_drop_a_prompt_that_repeats_the_summary(server, s3):
    finished_job(s3, J1, "0", spec={"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r"}})
    finished_job(s3, J2, "0", spec={"mode": "run", "prompt": "Line one\nline two", "repo": {"slug": "o/r"}})
    status, headers, data = api(server, "/api/jobs")
    by = {j["id"]: j for j in data["jobs"]}
    assert "prompt" not in by[J1] and by[J1]["summary"] == "Fix it"
    assert by[J2]["prompt"] == "Line one\nline two"
    etag = headers["ETag"]
    status, headers, body = call(server, "/api/jobs", {"X-Kr-Token": "tok", "If-None-Match": etag})
    assert (status, body, headers["ETag"]) == (304, b"", etag)
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok", "If-None-Match": '"other"'})[0] == 200
    assert call(server, "/api/jobs?limit=33", {"X-Kr-Token": "tok", "If-None-Match": etag})[0] == 200  # another list
    assert call(server, "/api/jobs", {"If-None-Match": etag})[0] == 403  # no token, no 304


def test_log_reuses_the_exit_code_of_the_job_list_and_rechecks_the_live_tail_rarely(s3):
    finished_job(s3, J1, "0", log="one\n")
    clock = Clock()
    data = office.OfficeData(s3, BUCKET, DEV, clock=clock)
    data.jobs()
    s3.gets.clear()
    assert data.log(J1, 0)["done"] is True
    assert not [k for k, _ in s3.gets if k.endswith(("exit_code", "exit_code-live"))]
    running_job(s3, J2)
    put_live(s3, J2, "old line\nnew\n", size=500)
    assert data.log(J2, -1)["live"] is True
    s3.gets.clear()
    data.log(J2, -1)
    assert not [k for k, _ in s3.gets if k.endswith("log-tail-live")]  # asked less than 10 s ago
    clock.now += office.LIVE_RECHECK_SECONDS + 1
    data.log(J2, -1)
    assert [k for k, _ in s3.gets if k.endswith("log-tail-live")]


def test_the_cached_live_tail_of_a_job_is_dropped_when_its_grace_is_over(s3):
    import time as _time
    running_job(s3, J1)
    put_live(s3, J1, "old line\nnew\n", size=500)
    data = office.OfficeData(s3, BUCKET, DEV)
    data.jobs()
    assert data._meta[J1]["live"]
    data.log(J1, -1)
    assert data._live[J1]
    s3.put(J1, "exit_code", "0")
    s3.modified[key(J1, "exit_code")] = datetime.datetime.fromtimestamp(_time.time() - office.LIVE_GRACE_SECONDS - 5, datetime.timezone.utc)
    data._meta[J1].pop("exit_code", None)
    prefix = f"agents/users/{DEV}/jobs/{J1}/"
    office.read_job(s3, BUCKET, prefix, _time.time(), data._meta[J1])
    assert "live" not in data._meta[J1]
    data._load_jobs()
    assert J1 not in data._live or not data._live[J1]


# ------------------------------------------------------------------ run_office error paths


def _stop_at_once(monkeypatch):
    monkeypatch.setattr(office.OfficeServer, "serve_forever", lambda self, *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))


def test_run_office_serves_when_no_browser_can_be_opened(s3, monkeypatch, capsys):
    served = []
    monkeypatch.setattr(office, "_can_open_browser", lambda: True)

    def no_browser(url):
        raise office.webbrowser.Error("could not locate runnable browser")

    monkeypatch.setattr(office.webbrowser, "open", no_browser)
    monkeypatch.setattr(office.OfficeServer, "serve_forever", lambda self, *a, **k: served.append(1))
    assert office.run_office(s3, BUCKET, DEV, 0, True) == 0 and served == [1]
    assert "Could not open a browser" in capsys.readouterr().err


def test_run_office_does_not_open_a_browser_when_told_not_to(s3, monkeypatch):
    def fail(url):
        raise AssertionError("the browser must not be opened")

    monkeypatch.setattr(office.webbrowser, "open", fail)
    _stop_at_once(monkeypatch)
    assert office.run_office(s3, BUCKET, DEV, 0, False) == 0


def test_run_office_closes_the_server_when_serving_fails(s3, monkeypatch):
    closed = []
    real_close = office.OfficeServer.server_close
    monkeypatch.setattr(office.OfficeServer, "server_close", lambda self: (closed.append(1), real_close(self)))

    def boom(self, *a, **k):
        raise RuntimeError("serve failed")

    monkeypatch.setattr(office.OfficeServer, "serve_forever", boom)
    with pytest.raises(RuntimeError, match="serve failed"):
        office.run_office(s3, BUCKET, DEV, 0, False)
    assert closed == [1]


# ------------------------------------------------------------------ read_job, _complete_utf8 and the job list


@pytest.mark.parametrize("text, code", [("abc", None), ("0x1", None), ("-1", -1)])
def test_an_exit_code_that_is_not_a_plain_number_still_finishes_the_job(s3, text, code):
    finished_job(s3, J1, text)
    job = office.read_job(s3, BUCKET, key(J1, ""), _time.time())
    assert job["state"] == "finished" and job["exit_code"] == code and job["activity"] == "failed"


def test_a_heartbeat_from_the_future_does_not_make_a_job_stale(s3):
    running_job(s3, J1)
    s3.put(J1, "heartbeat-live", str(int(_time.time()) + 3600))
    job = office.read_job(s3, BUCKET, key(J1, ""), _time.time())
    assert job["state"] == "running" and job["beat_age"] == 0


@pytest.mark.parametrize("spec", [[], "text", 5, {"repo": "o/r"}, {"repo": {"slug": "o/r", "fork": 7}}, {"repo": ["o/r"]}])
def test_a_spec_of_the_wrong_shape_gives_a_job_without_links(s3, spec):
    finished_job(s3, J1, "0", spec=spec, log="https://github.com/o/r/pull/1\n")
    job = office.read_job(s3, BUCKET, key(J1, ""), _time.time())
    assert job["state"] == "finished" and job["links"]["compare"] is None and job["repo"] in (None, "o/r")


def test_complete_utf8_only_cuts_an_unfinished_character_at_the_end():
    for char in ("a", "é", "€", "😀"):
        raw = char.encode()
        for cut in range(1, len(raw) + 1):
            data = b"xy" + raw[:cut]
            out = office._complete_utf8(data)
            assert data.startswith(out) and len(data) - len(out) <= 3
            assert out == data if cut == len(raw) else out == b"xy"
    assert office._complete_utf8(b"") == b"" and office._complete_utf8(b"ab\x80") == b"ab\x80"  # a lone continuation byte stays


class PagedS3(StubS3):
    """Lists the jobs in three pages, one of them without CommonPrefixes, and records parallel reads."""

    def __init__(self):
        super().__init__()
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def get_paginator(self, name):
        stub = self

        class Pager:
            def paginate(self, Bucket, Prefix, Delimiter):
                names = sorted({k[len(Prefix):].split("/")[0] for k in stub.objects if k.startswith(Prefix)})
                third = len(names) // 3 or 1
                yield {"CommonPrefixes": [{"Prefix": f"{Prefix}{n}/"} for n in names[:third]]}
                yield {"KeyCount": 0}
                yield {"CommonPrefixes": [{"Prefix": f"{Prefix}{n}/"} for n in names[third:]]}

        return Pager()

    def get_object(self, **kw):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            _time.sleep(0.002)
            return super().get_object(**kw)
        finally:
            with self.lock:
                self.active -= 1


def test_the_job_list_joins_pages_sorts_across_them_and_reads_at_most_eight_jobs_at_once():
    store = PagedS3()
    ids = [f"j20261203-2200{n:02d}-{n:04x}" for n in range(30)]
    for job in ids:
        finished_job(store, job, "0")
    data = office.OfficeData(store, BUCKET, DEV, max_jobs=100)
    data._want = 100
    listed = data._load_jobs()["jobs"]
    assert [j["id"] for j in listed] == sorted(ids, reverse=True)
    assert 1 < store.peak <= 8


GUARD_LOG = "[tool] a\n[tool] b\n[tool] Sub-agent: x\nkr-guard BLOCKED: git push to main\nHint: push your branch\n"


def test_whole_log_counts_from_result_json_replace_the_tail_numbers(server, s3):
    finished_job(s3, J1, "0", spec=RESULT_SPEC, log=GUARD_LOG)
    put_result(s3, J1, status="clean", counts={"tools": 40, "subagents": 3, "blocked": 7, "truncated": True,
               "guard": [{"msg": "git push to main", "hint": "push your branch", "count": 6}, "junk"]})
    finished_job(s3, J2, "0", spec=RESULT_SPEC, log=GUARD_LOG)
    put_result(s3, J2, status="clean")  # an older runtime: no counts
    jobs = {j["id"]: j for j in api(server, "/api/jobs")[2]["jobs"]}
    assert (jobs[J1]["tools"], jobs[J1]["subagents"], jobs[J1]["blocked"], jobs[J1]["result"]["counts"]["blocked"]) == (40, 3, 7, 7)
    assert jobs[J1]["result"]["counts"]["guard"] == [{"msg": "git push to main", "hint": "push your branch", "count": 6}]
    assert jobs[J1]["result"]["counts"]["truncated"] is True
    assert (jobs[J2]["tools"], jobs[J2]["blocked"]) == (2, 1)
    assert "counts" not in jobs[J2]["result"]


def test_odd_counts_in_result_json_are_cleaned(server, s3):
    finished_job(s3, J1, "0")
    put_result(s3, J1, status="clean", counts={"tools": -1, "subagents": "x", "blocked": True, "guard": "no"})
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["result"]["counts"] == {"tools": 0, "subagents": 0, "blocked": 0, "guard": [], "truncated": False}


def test_index_puts_the_script_nonce_on_the_style_tag(server):
    _, headers, body = call(server, "/?token=tok")
    nonce = re.search(r"style-src 'nonce-([\w-]+)'", headers["Content-Security-Policy"]).group(1)
    assert f'<style nonce="{nonce}">' in body.decode()
    raw = resources.files("nightshift").joinpath("office_static/index.html").read_text(encoding="utf-8")
    assert "style=" not in raw


def test_local_repo_slugs_come_from_the_remotes_of_the_current_repository(monkeypatch):
    from nightshift import commands as c
    from nightshift import gitlocal
    monkeypatch.setattr(gitlocal, "repo_root", lambda: "root")
    monkeypatch.setattr(gitlocal, "github_remote_urls",
                        lambda root: ["https://github.com/Me/Repo.git", "https://github.com/Up/Repo.git"])
    assert c._local_repo_slugs() == ["me/repo", "up/repo"]

    def no_repo():
        raise gitlocal.KrError("not a repository")
    monkeypatch.setattr(gitlocal, "repo_root", no_repo)
    assert c._local_repo_slugs() == []


def test_the_page_marks_links_to_other_repositories_as_unverified():
    js = resources.files("nightshift").joinpath("office_static/office.js").read_text(encoding="utf-8")
    assert "trusted_repos" in js and "unverified link to" in js and "'Open ' + lk.repo" in js

