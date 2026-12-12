"""kr office module "helpdesk": /api/health on the server, and the module's summary logic in node."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from importlib import resources

import pytest
from botocore.exceptions import SSOTokenLoadError
from office_mod_helper import check_module_is_served_and_registers
from test_office import BUCKET, DEV, J2, StubS3, finished_job

from kiro_remote import office

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-helpdesk.js").read_text(encoding="utf-8")


def serve(s3, **kw):
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok", **kw)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return srv, thread


def stop(srv, thread):
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def get(srv, token="tok"):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/health", headers={"X-Kr-Token": token} if token else {})
    with urllib.request.urlopen(req, timeout=10) as reply:
        return json.loads(reply.read())


def by_id(report):
    return {c["id"]: c for c in report["checks"]}


def test_m_helpdesk_is_served_and_registers():
    check_module_is_served_and_registers("helpdesk")


def test_health_is_fine_with_readable_s3_and_no_session():
    store = StubS3()
    finished_job(store, J2, "0")
    srv, thread = serve(store, sessions=lambda: {"sessions": []})
    try:
        report = get(srv)
    finally:
        stop(srv, thread)
    checks = by_id(report)
    assert report["overall"] == "ok" and checks["aws"]["status"] == "ok" and checks["session"]["status"] == "ok"
    assert checks["session"]["fix"] is None and checks["version"]["fix"] == "kr upgrade"


def test_health_needs_the_token():
    srv, thread = serve(StubS3())
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            get(srv, token="wrong")
        assert err.value.code == 403
        err.value.close()
        with pytest.raises(urllib.error.HTTPError) as err:
            get(srv, token=None)
        assert err.value.code == 403
        err.value.close()
    finally:
        stop(srv, thread)


def test_expired_login_is_a_problem_with_the_login_command_and_no_error_text():
    broken = StubS3()
    broken.error = SSOTokenLoadError(error_msg="The SSO session has expired SECRET-DETAIL")
    srv, thread = serve(broken, profile="dev")
    try:
        report = get(srv)
    finally:
        stop(srv, thread)
    aws = by_id(report)["aws"]
    assert report["overall"] == "bad" and aws["status"] == "bad"
    assert aws["fix"] in ("aws sso login --profile dev",) or aws["fix"].startswith("aws sso login --profile ")
    assert "SECRET-DETAIL" not in json.dumps(report)


def test_odd_profile_name_never_reaches_the_command():
    broken = StubS3()
    broken.error = SSOTokenLoadError(error_msg="expired")
    srv, thread = serve(broken, profile="x; rm -rf /")
    try:
        fix = by_id(get(srv))["aws"]["fix"]
    finally:
        stop(srv, thread)
    assert fix is None or ";" not in fix


def test_a_running_session_warns_with_kr_stop():
    srv, thread = serve(StubS3(), sessions=lambda: {"sessions": [{"id": "s" * 40, "probably_alive": True}]})
    try:
        report = get(srv)
    finally:
        stop(srv, thread)
    session = by_id(report)["session"]
    assert session["status"] == "warn" and session["fix"] == "kr stop" and report["overall"] == "warn"


def session_report(rows, jobs):
    class Data:
        profile = None

        def jobs(self):
            return {"jobs": jobs}

    return by_id(office.health_report(Data(), {"sessions": rows}, now=1_800_000_000))["session"]


def test_a_session_is_a_problem_only_when_it_is_billed_and_idle():
    up = {"probably_alive": True, "idle_seconds": 1800, "age_seconds": 3600}
    billed = session_report([up], [{"state": "finished"}])
    assert billed["status"] == "warn" and billed["fix"] == "kr stop" and billed["problem"] == "session billed, no jobs running"
    assert "idle for 30 min" in billed["detail"]
    assert session_report([up], [{"state": "running", "beat_age": 5}])["status"] == "ok"  # a job runs on it: no warning
    assert session_report([dict(up, idle_seconds=60)], [])["status"] == "ok"  # only just used
    limit = session_report([dict(up, idle_seconds=60, age_seconds=7.5 * 3600)], [{"state": "running", "beat_age": 5}])
    assert limit["status"] == "warn" and limit["problem"] == "session ends soon (8 h limit)" and limit["fix"] is None  # busy, but jobs end with it


def test_the_report_is_cached_for_sixty_seconds():
    rows = {"sessions": []}
    srv, thread = serve(StubS3(), sessions=lambda: rows)
    try:
        first = get(srv)
        rows["sessions"] = [{"probably_alive": True}]
        assert get(srv) == first
        srv.ticket_clock = lambda: 10**9  # a clock far ahead: the cache has run out
        assert by_id(get(srv))["session"]["status"] == "warn"
    finally:
        stop(srv, thread)


def test_old_heartbeat_of_a_running_job_warns_about_job_data():
    class Data:
        profile = None

        def jobs(self):
            return {"jobs": [{"state": "running", "beat_age": 600, "started_at": "2026-12-03T22:10:00Z"}]}

    report = office.health_report(Data(), {}, now=1_800_000_000)
    assert by_id(report)["jobs"]["status"] == "warn" and by_id(report)["jobs"]["fix"] == "kr doctor"


DRIVER = r"""
const mods = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const m = mods[0], input = JSON.parse(process.env.INPUT);
console.log(JSON.stringify({ sum: m.summarize(m.cleanChecks(input.data)), clean: m.cleanChecks(input.data), none: m.summarize(null),
  cmds: input.cmds.map(c => m.safeCommand(c)) }));
"""


def run(data, cmds=()):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    import os
    env = dict(os.environ, INPUT=json.dumps({"data": data, "cmds": list(cmds)}))
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_summary_picks_the_worst_check_and_names_the_problem():
    ok = {"id": "aws", "label": "AWS", "status": "ok", "detail": "", "fix": None}
    assert run({"checks": [ok]})["sum"] == {"status": "ok", "word": "ALL OK", "fix": ""}
    warn = {"id": "session", "label": "S", "status": "warn", "detail": "x", "fix": "kr stop"}
    bad = {"id": "aws", "label": "A", "status": "bad", "detail": "x", "fix": "aws login"}
    assert run({"checks": [ok, warn]})["sum"] == {"status": "warn", "word": "session still running", "fix": "kr stop"}
    assert run({"checks": [warn, bad]})["sum"] == {"status": "bad", "word": "AWS login needed", "fix": "aws login"}
    assert run({"checks": [{"id": "zzz", "status": "warn"}]})["sum"]["word"] == "check needed"
    named = {"id": "session", "label": "S", "status": "warn", "problem": "session billed, no jobs running", "detail": "x", "fix": "kr stop"}
    assert run({"checks": [ok, named]})["sum"]["word"] == "session billed, no jobs running"  # the chip names the problem, not the command
    assert run({"checks": []})["none"] == {"status": "unknown", "word": "?"}


def test_only_known_copy_commands_survive_and_bad_input_is_dropped():
    data = {"checks": [{"id": "a", "status": "warn", "fix": "rm -rf /"}, {"id": "b", "status": "weird", "fix": "kr stop"}, 5, None]}
    res = run(data, ["kr stop", "kr upgrade", "aws sso login --profile dev", "kr stop; rm x", "aws sso login --profile a b", "kr run"])
    assert [c["fix"] for c in res["clean"]] == [None, "kr stop"] and res["clean"][1]["status"] == "warn"
    assert res["cmds"] == [True, True, True, False, False, False]
    assert run({"nope": 1})["none"]["status"] == "unknown"
