"""r4 flow, shard, doctor: capped final log, no-summary shard log, doctor runtime check in parallel."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import doctor, flow, shard

JOB = "j20261208-000000-abcdef"
PREFIX = "dev/jobs/" + JOB + "/"


class FakeS3:
    def __init__(self, objects, metadata=None):
        self.objects, self.metadata, self.gets = objects, metadata or {}, []

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        name = Key.rsplit("/", 1)[-1]
        if name not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        data = self.objects[name].encode("utf-8")
        return {"Body": SimpleNamespace(read=lambda: data), "Metadata": self.metadata.get(name, {})}


def reader(s3, **kw):
    r = flow.S3Reader(s3, "b", "dev", **kw)
    return r


def test_capped_final_tail_beats_the_lagging_mount_log():
    tail = "...\nKR_PLAN_DONE\n[kr] finished with exit code 0\n"
    s3 = FakeS3({"exit_code-live": "0", "output-final.log": tail, "output.log": "old start of the log\n"},
                {"output-final.log": {"log-size": "9000000"}})
    result = reader(s3).read(JOB)
    assert result is not None and "KR_PLAN_DONE" in result.log and result.exit_code == 0


def test_capped_final_tail_wins_when_the_mount_copy_is_missing():
    tail = "KR_PLAN_DONE\n"
    s3 = FakeS3({"exit_code-live": "0", "output-final.log": tail}, {"output-final.log": {"log-size": "9000000"}})
    result = reader(s3).read(JOB)
    assert result is not None and "KR_PLAN_DONE" in result.log


def test_mount_log_with_the_finish_line_still_wins_over_a_tail_without_it():
    s3 = FakeS3({"exit_code-live": "0", "output-final.log": "tail\n",
                 "output.log": "whole log\nKR_X\n[kr] finished with exit code 0\n"},
                {"output-final.log": {"log-size": "9000000"}})
    result = reader(s3).read(JOB)
    assert result is not None and "KR_X" in result.log


class Read:
    def __init__(self, text, rc=0):
        self.text, self.rc, self.commands = text, rc, []

    def remote(self, session):
        outer = self

        class R:
            def run(self, command):
                outer.commands.append(command)
                return outer.rc, outer.text

        return R()


def shard_run(ctx):
    return SimpleNamespace(ctx=ctx, poll=0.0)


def test_read_log_returns_the_session_text_without_a_summary(monkeypatch):
    ctx = Read("ERROR collecting tests/test_a.py\nImportError: boom\n")
    monkeypatch.setattr(shard.time, "sleep", lambda *_: pytest.fail("slept"))
    monkeypatch.setattr(c, "_s3_text", lambda *a: pytest.fail("S3 read"))
    assert "ImportError" in shard._read_log(shard_run(ctx), JOB, "sess")


def test_read_log_falls_through_to_s3_when_the_session_read_failed(monkeypatch):
    ctx = Read("tail: cannot open", rc=1)
    monkeypatch.setattr(shard.time, "sleep", lambda *_: None)
    monkeypatch.setattr(c, "_s3_text", lambda *a: "3 passed in 1s\n")

    class Ctx(Read):
        def s3(self):
            return None

        cfg = SimpleNamespace(bucket="b", developer="dev")

    ctx.__class__ = Ctx
    assert "3 passed" in shard._read_log(shard_run(ctx), JOB, "sess")


@pytest.fixture(autouse=True)
def _doctor_clean():
    doctor._failures = 0
    yield
    doctor._failures = 0


@pytest.fixture
def fake_doctor(monkeypatch):
    from kiro_remote.config import Config, State

    log = []
    cfg = SimpleNamespace(profile=None, region="r", developer="dev", github_user="alice", idle_timeout=60,
                          engine="kiro", engines=("kiro",))
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(doctor, "developer_engines", lambda cfg: ("kiro",))
    monkeypatch.setattr(doctor, "config_dir", lambda: __import__("pathlib").Path("x"))
    monkeypatch.setattr(State, "load", classmethod(lambda cls: SimpleNamespace(
        session_is_fresh=lambda t: False, session=None)))
    monkeypatch.setattr(doctor, "_refuse_unreadable", lambda state: None)
    monkeypatch.setattr(doctor, "_check_malformed_sessions", lambda report: None)
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/git")
    return SimpleNamespace(log=log, cfg=cfg)


def test_runtime_check_starts_before_the_aws_checks_finish(fake_doctor, monkeypatch, capsys):
    started, release = threading.Event(), threading.Event()
    sts = SimpleNamespace(get_caller_identity=lambda: {"Arn": "arn:x"})
    monkeypatch.setattr(doctor, "make_session", lambda p, r: SimpleNamespace(client=lambda n: sts))

    def checks(session, cfg, profile, result):
        assert started.wait(5), "runtime check was not started in parallel"
        release.set()
        return {}

    monkeypatch.setattr(doctor, "_run_checks", checks)
    from kiro_remote import commands

    class Ctx:
        def __init__(self, profile=None, region=None):
            pass

        @contextmanager
        def tool_session(self):
            started.set()
            assert release.wait(5)
            yield SimpleNamespace(run_json=lambda cmd: {"cpus": 2, "memory_gb": 8, "node": "n", "kiro_cli": "k",
                                                        "storage_mounted": True, "kiro_key": True,
                                                        "github_token": True, "github_login": "alice"})

    monkeypatch.setattr(commands, "Context", Ctx)
    doctor.run_doctor(False)
    out = capsys.readouterr()
    assert "Session: 2 vCPU" in out.out
    assert out.out.index("AWS login") < out.out.index("Session: 2 vCPU")


@pytest.mark.parametrize("login_ok,quick", [(False, False), (True, True)])
def test_runtime_check_is_not_started_on_failed_login_or_quick(fake_doctor, monkeypatch, login_ok, quick):
    def sts_call():
        if not login_ok:
            raise RuntimeError("expired")
        return {"Arn": "arn:x"}

    sts = SimpleNamespace(get_caller_identity=sts_call)
    monkeypatch.setattr(doctor, "make_session", lambda p, r: SimpleNamespace(client=lambda n: sts))
    monkeypatch.setattr(doctor, "_run_checks", lambda *a: {})
    from kiro_remote import commands

    class Ctx:
        def __init__(self, *a, **k):
            pytest.fail("a session was started")

    monkeypatch.setattr(commands, "Context", Ctx)
    doctor.run_doctor(quick)


def test_runtime_error_is_a_fail_line(fake_doctor, monkeypatch, capsys):
    sts = SimpleNamespace(get_caller_identity=lambda: {"Arn": "arn:x"})
    monkeypatch.setattr(doctor, "make_session", lambda p, r: SimpleNamespace(client=lambda n: sts))
    monkeypatch.setattr(doctor, "_run_checks", lambda *a: {})
    from kiro_remote import commands

    class Ctx:
        def __init__(self, *a, **k):
            raise RuntimeError("no vm")

    monkeypatch.setattr(commands, "Context", Ctx)
    assert doctor.run_doctor(False) == 1
    assert "[FAIL] Runtime session" in capsys.readouterr().out
