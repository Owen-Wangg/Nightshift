"""r3-fanreaders: one wait for all fan groups, and readers that take the *-live objects first."""

from __future__ import annotations

import io
import json
import threading
import types

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import merge, office, wait
from kiro_remote.config import State


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))


class Ctx:
    def __init__(self, s3=None):
        self.cfg = types.SimpleNamespace(developer="dev", bucket="b")
        self.state = State()
        self._s3 = s3

    def s3(self):
        return self._s3


class FakeS3:
    def __init__(self, objects):
        self.objects = objects
        self.gets = []

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        for name, body in self.objects.items():
            if Key.endswith(name) and (Key.rsplit("/", 1)[-1] == name):
                return {"Body": io.BytesIO(body.encode())}
        raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")


def test_spread_waits_once_in_the_main_thread_and_failure_beats_stopped(monkeypatch):
    ctx = Ctx()
    groups = [(f"kr-dev-{n:033d}", [n]) for n in range(2)]
    codes = {0: 125, 1: 0}

    def fake_cmd_fan(ctx_, _session, _indexes, _ready, _started_out, wait=None, report=None, **kw):
        assert wait is None and report is None  # the groups never wait themselves
        _started_out.extend([f"job{_indexes[0]}a", f"job{_indexes[0]}b"])
        _ready.set()
        return codes[_indexes[0]]

    calls = []

    def fake_wait(ctx_, refs, timeout_min=None, **kw):
        calls.append((threading.current_thread() is threading.main_thread(), sorted(refs), kw))
        return 1

    monkeypatch.setattr(c, "cmd_fan", fake_cmd_fan)
    monkeypatch.setattr(wait, "cmd_wait", fake_wait)
    assert c._fan_spread(ctx, groups, {"wait": True, "report": True, "tail": 5}) == 1
    assert calls == [(True, ["job0a", "job0b", "job1a", "job1b"], {"report": True, "tail": 5})]


def test_spread_without_wait_does_not_wait_and_exit_code_is_max(monkeypatch):
    ctx = Ctx()
    groups = [(f"kr-dev-{n:033d}", [n]) for n in range(2)]
    monkeypatch.setattr(c, "cmd_fan", lambda ctx_, _session, _indexes, _ready, **kw: (_ready.set(), 125 * _indexes[0])[1])
    monkeypatch.setattr(wait, "cmd_wait", lambda *a, **k: pytest.fail("no wait asked"))
    assert c._fan_spread(ctx, groups, {}) == 125


def test_keep_old_guards_reads_spec_live_first():
    s3 = FakeS3({"spec-live": json.dumps({"protect_tests": True, "role": "reviewer"})})
    protect, role = c._keep_old_guards(Ctx(s3), "j20260101-000000-abcd", False, None)
    assert protect is True and role in ("reviewer", None)
    assert protect


def test_keep_old_guards_falls_back_to_spec_json():
    s3 = FakeS3({"spec.json": json.dumps({"protect_tests": True})})
    assert c._keep_old_guards(Ctx(s3), "j20260101-000000-abcd", False, None)[0] is True


def test_job_from_s3_sees_a_job_with_only_spec_live():
    s3 = FakeS3({"spec-live": json.dumps({"mode": "run", "prompt": "do it", "repo": {"slug": "o/r"}})})
    job = c._job_from_s3(s3, "b", "dev/j20260101-000000-abcd/", 1e10)
    assert job and job["summary"] == "do it" and job["repo"] == "o/r"


def test_office_readers_prefer_live_objects():
    s3 = FakeS3({"spec-live": json.dumps({"mode": "run"}), "result-live": json.dumps({"status": "clean"})})
    assert office.read_meta(s3, "b", "p/")["spec"] == {"mode": "run"}
    assert office.read_result(s3, "b", "p/", {}, 0)["status"] == "clean"


def test_merge_intents_read_result_live(monkeypatch):
    s3 = FakeS3({"result-live": json.dumps({"branch": "agent/x"})})
    monkeypatch.setattr(c, "_jobs_from_s3", lambda ctx, n: [{"id": "j1", "mode": "run", "repo": "o/r", "summary": "S"}])
    assert merge.branch_intents(Ctx(s3), "o/r", ["agent/x"]) == {"agent/x": "S"}


def test_big_fan_without_new_session_prints_a_shard_hint(monkeypatch, tmp_path, capsys):
    path = tmp_path / "p.txt"
    path.write_text("".join(f"task {i}\n" for i in range(c.FAN_JOBS_PER_VM + 1)), encoding="utf-8")
    monkeypatch.setattr(c, "resolve_repo", lambda ctx_, arg: types.SimpleNamespace(slug="o/r", to_json=dict))
    monkeypatch.setattr(c, "engine_and_model", lambda e, m, cfg: ("kiro", m))

    class Stop(Exception):
        pass

    def boom(*a, **k):
        raise Stop

    monkeypatch.setattr(Ctx, "work_session", boom, raising=False)
    with pytest.raises(Stop):
        c.cmd_fan(Ctx(), str(path), None, None, None, False)
    assert "kr shard" in capsys.readouterr().err
