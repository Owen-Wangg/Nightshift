"""Tests for kr office (office.py): a stub S3, the HTTP rules, and a real server on a random port."""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import urllib.error
import urllib.request
from importlib import resources

import pytest
from botocore.exceptions import ClientError

from kiro_remote import cli, office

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

    def put(self, job, name, data):
        self.objects[key(job, name)] = data.encode() if isinstance(data, str) else data

    def get_object(self, Bucket, Key, Range=None):
        self.gets.append((Key, Range))
        if self.error:
            raise self.error
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        data = self.objects[Key]
        if Range is None:
            reply = {"Body": Body(data)}
            if Key in self.modified:
                reply["LastModified"] = self.modified[Key]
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
            def paginate(self, Bucket, Prefix, Delimiter):
                if stub.error:
                    raise stub.error
                seen = sorted({k[len(Prefix):].split("/")[0] for k in stub.objects if k.startswith(Prefix)})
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
    assert running == {"id": J2, "short": "0a1b", "role": "ops", "role_source": "inferred",
                       "mode": "exec", "repo": None,
                       "summary": "npm test " + "x" * 111, "prompt": "npm test " + "x" * 200, "state": "running", "exit_code": None,
                       "started_at": "2026-12-03T23:00:00Z", "activity": "tool", "last_line": "[tool] Read a",
                       "tools": 1, "subagents": 0, "blocked": 0,
                       "branch": None, "links": {"compare": None, "pr": None}}
    assert done["state"] == "finished" and done["exit_code"] == 0 and done["activity"] == "done"
    assert done["role"] == "dev" and done["repo"] == "o/r" and (done["tools"], done["subagents"]) == (1, 1)


def test_summary_is_the_first_line_and_prompt_is_the_full_text(server, s3):
    long_prompt = "First line\n\n" + "detail " * 1000
    finished_job(s3, J1, spec={"mode": "run", "prompt": long_prompt, "repo": {"slug": "o/r"}})
    job = api(server, "/api/jobs")[2]["jobs"][0]
    assert job["summary"] == "First line"
    assert job["prompt"] == long_prompt[:office.PROMPT_CHARS]

def test_jobs_returns_at_most_30_newest(server, s3):
    for n in range(35):
        finished_job(s3, f"j20261203-2200{n:02d}-abcd", "0")
    _, _, data = api(server, "/api/jobs")
    ids = [j["id"] for j in data["jobs"]]
    assert len(ids) == 30 and ids == sorted(ids, reverse=True) and ids[0].endswith("-abcd")
    assert ids[0] == "j20261203-220034-abcd"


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
        assert call(server, "/static/index.html", host=host)[0] == 403, host


def test_index_needs_the_token_in_the_query(server):
    assert call(server, "/")[0] == 403
    assert call(server, "/?token=bad")[0] == 403
    status, headers, body = call(server, "/?token=tok")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    raw = resources.files("kiro_remote").joinpath("office_static/index.html").read_text(encoding="utf-8")
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", headers["Content-Security-Policy"]).group(1)
    assert body.decode() == raw.replace("__KR_TOKEN__", "tok").replace("__KR_NONCE__", nonce)


def test_static_files_need_no_token_but_only_safe_names(server, tmp_path):
    assert call(server, "/static/index.html")[0] == 200
    for name in ("..", ".", "...", "a/b", "nope.js", "%2e%2e%2fsecret", "a%2fb", "x%20y"):
        assert call(server, f"/static/{name}")[0] == 404, name
    assert call(server, "/static/")[0] == 404


def test_only_get_is_allowed(server):
    assert call(server, "/api/jobs", {"X-Kr-Token": "tok"}, method="POST")[0] == 405


# ------------------------------------------------------------------ packaging, start-up, CLI


def test_the_page_ships_inside_the_package():
    page = resources.files("kiro_remote").joinpath("office_static", "index.html")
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
    monkeypatch.setattr(office.webbrowser, "open", opened.append)

    def interrupt(self, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(office.OfficeServer, "serve_forever", interrupt)
    assert office.run_office(s3, BUCKET, DEV, 0, True) == 0
    url = capsys.readouterr().out.strip()
    assert url.startswith("http://127.0.0.1:") and "/?token=" in url and opened == [url]
    assert office.run_office(s3, BUCKET, DEV, 0, False) == 0 and opened == [url]


def test_cli_office_passes_port_and_browser_flag(monkeypatch):
    seen = {}
    from kiro_remote import commands as c

    class FakeCtx:
        def __init__(self, *a):
            pass

    monkeypatch.setattr(c, "Context", FakeCtx)
    monkeypatch.setattr(c, "cmd_office", lambda ctx, port, browser: seen.update(port=port, browser=browser) or 0)
    assert cli.main(["office", "--port", "8123", "--no-browser"]) == 0
    assert seen == {"port": 8123, "browser": False}
    assert cli.main(["office"]) == 0 and seen == {"port": 0, "browser": True}


def test_cli_roles_match_the_commands_module():
    from kiro_remote import commands as c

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
        now[0] += 0.2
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
                          ("/static/index.html", {}), ("/nope", {})):
        _, got, _ = call(server, path, headers)
        csp = got["Content-Security-Policy"]
        assert "unsafe-inline'; style" not in csp and "script-src 'unsafe-inline'" not in csp, path
        if path.startswith("/?"):
            assert re.search(r"script-src 'nonce-[\w-]+'; style-src 'unsafe-inline'", csp), path
        else:
            assert "script-src 'none'; style-src 'unsafe-inline'" in csp, path
        assert got["X-Frame-Options"] == "DENY" and got["Cross-Origin-Resource-Policy"] == "same-origin"


def test_index_gets_the_token_and_a_matching_fresh_nonce(server):
    pair = call(server, "/?token=tok")[1]["Set-Cookie"].split(";")[0]
    seen = set()
    for headers, path in (({}, "/?token=tok"), ({"Cookie": pair}, "/")):  # a cookie-only load must carry the token too
        _, got, body = call(server, path, headers)
        text = body.decode()
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", got["Content-Security-Policy"]).group(1)
        assert f'<script nonce="{nonce}">' in text and 'name="kr-token" content="tok"' in text
        assert "__KR_TOKEN__" not in text and "__KR_NONCE__" not in text
        seen.add(nonce)
    assert len(seen) == 2


def test_the_listener_does_not_share_its_port_on_windows():
    assert office.OfficeServer.allow_reuse_address == (os.name != "nt")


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
    status, headers, _ = call(server, "/static/index.html")
    assert status == 200 and headers["Content-Type"] == "text/html; charset=utf-8"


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
