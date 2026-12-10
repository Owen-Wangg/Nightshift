"""Remote.wake/run/stop retries, split_script, and doctor reentrancy and read probe."""

from __future__ import annotations

import botocore.exceptions as be
import pytest
from test_doctor import Stub, env, run  # noqa: F401 - env is a fixture

from kiro_remote import doctor, remote
from kiro_remote.config import KrError, State


class Boto:
    def __init__(self, client):
        self.c, self.configs = client, []
        self.region_name = "ca-central-1"

    def client(self, name, config=None):
        self.configs.append(config)
        return self.c


class Body:
    def read(self):
        return b""


def test_wake_retries_read_timeout(monkeypatch):
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)
    calls = []

    class C:
        def invoke_agent_runtime(self, **kw):
            calls.append(1)
            if len(calls) < 3:
                raise be.ReadTimeoutError(endpoint_url="x")
            return {"response": Body()}

    r = remote.Remote(Boto(C()), "arn", "s" * 40)
    r.wake()
    assert len(calls) == 3


def test_wake_does_not_retry_other_errors(monkeypatch):
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)

    class C:
        def invoke_agent_runtime(self, **kw):
            raise ValueError("bad")

    with pytest.raises(ValueError):
        remote.Remote(Boto(C()), "arn", "s" * 40).wake()


def test_stop_uses_same_config():
    class C:
        class exceptions:
            class ResourceNotFoundException(Exception):
                pass

        def stop_runtime_session(self, **kw):
            pass

    b = Boto(C())
    assert remote.Remote(b, "arn", "s" * 40).stop()
    assert b.configs[0].read_timeout == 180


def _remote(monkeypatch, outcomes):
    monkeypatch.setattr(remote.time, "sleep", lambda s: None)
    r = remote.Remote(Boto(None), "arn", "s" * 40)
    r._woken = True
    calls = []

    async def fake(script, flt):
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if outcome == "sent":
            r._script_sent = True
            raise be.ConnectionClosedError(endpoint_url="x")
        if isinstance(outcome, Exception):
            raise outcome
        flt.rc = 0

    monkeypatch.setattr(r, "_run_script", fake)
    return r, calls


def test_run_retries_failure_before_script_is_sent(monkeypatch):
    r, calls = _remote(monkeypatch, [be.ConnectionClosedError(endpoint_url="x"), None])
    assert r.run("true")[0] == 0
    assert len(calls) == 2


def test_run_does_not_retry_after_script_started(monkeypatch):
    r, calls = _remote(monkeypatch, ["sent", None])
    with pytest.raises(KrError):
        r.run("true")
    assert len(calls) == 1


def test_split_script_splits_on_newline_only():
    script = "echo a\u2028b\x0bc\x0cd\x85e\nnext\n"
    assert remote.split_script(script) == [script]
    assert remote.split_script("a\nb", limit=2) == ["a\n", "b"]


def test_doctor_counts_failures_per_result(env, capsys):  # noqa: F811
    doctor._failures = 0
    env["clients"]["s3"] = Stub(put_object=RuntimeError("x"), delete_object={})
    assert run() == 1
    assert doctor._failures == 0
    env["clients"]["s3"] = Stub(put_object={}, delete_object={}, list_objects_v2={})
    assert run() == 0


def test_doctor_probes_read_access(env, capsys):  # noqa: F811
    s3 = Stub(put_object={}, delete_object={}, list_objects_v2={})
    env["clients"]["s3"] = s3
    assert run() == 0
    assert s3.calls["list_objects_v2"][0]["Prefix"] == "agents/users/alice/jobs/"
    denied = be.ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "ListObjectsV2")
    env["clients"]["s3"] = Stub(put_object={}, delete_object={}, list_objects_v2=denied)
    assert run() == 1
    assert "Read access to job results" in capsys.readouterr().out


def test_doctor_final_hint_refuses_unreadable_state(env, monkeypatch, capsys):  # noqa: F811
    state = State()
    state._unreadable = True
    monkeypatch.setattr(State, "load", classmethod(lambda cls: state))
    import contextlib

    class FakeRemote:
        def run_json(self, cmd):
            return {"storage_mounted": True, "kiro_key": True, "claude_version": "2.1", "claude_access": True,
                    "github_token": True, "github_login": "Alice"}

    class Ctx:
        def __init__(self, *a):
            pass

        @contextlib.contextmanager
        def tool_session(self):
            yield FakeRemote()

    from kiro_remote import commands
    monkeypatch.setattr(commands, "Context", Ctx)
    assert doctor.run_doctor(False) == 0
    out = capsys.readouterr()
    assert "Couldn't tell whether a session is still running" in out.out
    assert "Checking the runtime itself" in out.err
