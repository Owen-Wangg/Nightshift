"""R3: stack and build polling schedule, runtime check after kr upgrade, parallel kr doctor, LARGE builds."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kiro_remote import doctor, provisioning
from kiro_remote.config import Config, KrError

RUNTIME_ARN = "arn:aws:bedrock-agentcore:ca-central-1:123456789012:runtime/kr_runtime-abc123"
IMAGE = "123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-5"


class Clock:
    """time.monotonic and time.sleep in one: sleeping moves the clock, nothing really waits."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(provisioning.time, "monotonic", c.monotonic)
    monkeypatch.setattr(provisioning.time, "sleep", c.sleep)
    return c


class FakeCf:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.describe_calls = 0
        self.event_calls = 0

    def describe_stack_events(self, StackName):
        self.event_calls += 1
        return {"StackEvents": []}

    def describe_stacks(self, StackName):
        self.describe_calls += 1
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"Stacks": [{"StackStatus": status}]}


def test_poll_interval_schedule():
    assert [provisioning.poll_interval(t) for t in (0, 29, 30, 59, 60, 600)] == [2, 2, 5, 5, 10, 10]


def test_wait_checks_first_without_sleeping(clock):
    cf = FakeCf(["UPDATE_COMPLETE"])
    provisioning._wait(cf, "kr-alice", 0)
    assert clock.sleeps == []
    assert cf.describe_calls == 1  # status comes from one describe_stacks per poll


def test_wait_polls_fast_then_slows_down(clock):
    cf = FakeCf(["UPDATE_IN_PROGRESS"] * 25 + ["UPDATE_COMPLETE"])
    provisioning._wait(cf, "kr-alice", 0)
    assert clock.sleeps[:15] == [2] * 15
    assert set(clock.sleeps[15:21]) == {5}
    assert clock.sleeps[21:] == [10] * (len(clock.sleeps) - 21)
    assert len(clock.sleeps) == 25
    assert cf.describe_calls == 26 and cf.event_calls == 26


def test_wait_still_times_out(clock):
    cf = FakeCf(["UPDATE_IN_PROGRESS"])
    with pytest.raises(KrError, match="Stopped waiting"):
        provisioning._wait(cf, "kr-alice", 0, timeout=120)
    assert sum(clock.sleeps) <= 120 + 10


def test_wait_failed_stack_raises(clock):
    with pytest.raises(KrError, match="ended in UPDATE_ROLLBACK_COMPLETE"):
        provisioning._wait(FakeCf(["UPDATE_ROLLBACK_COMPLETE"]), "kr-alice", 0)


class FakeControl:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def get_agent_runtime(self, agentRuntimeId):
        self.calls += 1
        assert agentRuntimeId == "kr_runtime-abc123"
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        status, uri = reply
        return {"status": status, "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": uri}}}


class FakeSession:
    def __init__(self, control):
        self.control = control

    def client(self, name):
        assert name == "bedrock-agentcore-control"
        return self.control


def test_runtime_wait_returns_when_ready_on_target_image(capsys):
    sleeps: list[float] = []
    control = FakeControl([("UPDATING", "old:build-4"), ("READY", "old:build-4"), ("READY", IMAGE)])
    assert provisioning._wait_runtime_image(FakeSession(control), RUNTIME_ARN, IMAGE, sleeps.append) is True
    assert sleeps == [2, 2] and control.calls == 3
    assert capsys.readouterr().out == ""


def test_runtime_wait_gives_a_hint_after_the_cap(capsys):
    sleeps: list[float] = []
    control = FakeControl([("UPDATING", "old:build-4")])
    assert provisioning._wait_runtime_image(FakeSession(control), RUNTIME_ARN, IMAGE, sleeps.append) is False
    assert sum(sleeps) == 58 and control.calls == provisioning.RUNTIME_READY_POLLS
    assert "kr doctor" in capsys.readouterr().err


def test_runtime_wait_ignores_unreadable_runtime(capsys):
    control = FakeControl([RuntimeError("AccessDenied")])
    assert provisioning._wait_runtime_image(FakeSession(control), RUNTIME_ARN, IMAGE, lambda s: None) is False
    assert capsys.readouterr().out == ""


def test_build_project_uses_large_compute():
    template = (Path(provisioning.__file__).parent / "templates" / "base.yaml").read_text(encoding="utf-8")
    assert "BUILD_GENERAL1_LARGE" in template and "BUILD_GENERAL1_SMALL" not in template


# ------------------------------------------------------------------ doctor in parallel

class Gate:
    """Each AWS call waits until all `parties` calls are in flight; serial code would time out."""

    def __init__(self, parties: int) -> None:
        self.barrier = threading.Barrier(parties, timeout=5)

    def hit(self) -> None:
        self.barrier.wait()


class SlowClient:
    def __init__(self, gate: Gate, replies: dict[str, object], gated: set[str]):
        self.gate, self.replies, self.gated, self.calls = gate, replies, gated, []

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.replies:
            raise AttributeError(name)

        def call(**kwargs):
            self.calls.append(name)
            if name in self.gated:
                self.gate.hit()
            reply = self.replies[name]
            if isinstance(reply, Exception):
                raise reply
            return reply

        return call


def _session(gate, runtime_uri=IMAGE, logs_error=None):
    ecr_reply = {"imageDetails": [{"imageTags": ["build-5"], "imagePushedAt": datetime.now(timezone.utc)}]}
    clients = {
        "bedrock-agentcore-control": SlowClient(gate, {"get_agent_runtime": {
            "agentRuntimeName": "kr_runtime", "status": "READY",
            "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": runtime_uri}}}}, {"get_agent_runtime"}),
        "cloudformation": SlowClient(gate, {"describe_stacks": {"Stacks": [{
            "StackStatus": "UPDATE_COMPLETE", "Parameters": [{"ParameterKey": "ImageUri", "ParameterValue": IMAGE}]}]}}, set()),
        "ssm": SlowClient(gate, {"get_parameter": {"Parameter": {"Value": IMAGE}}}, set()),
        "s3": SlowClient(gate, {"put_object": {}, "delete_object": {}, "list_objects_v2": {}}, {"put_object", "list_objects_v2"}),
        "logs": SlowClient(gate, {"describe_log_groups": logs_error or {"logGroups": []}}, {"describe_log_groups"}),
        "ecr": SlowClient(gate, {"describe_images": ecr_reply}, set()),
    }

    class S:
        def client(self, name, *a, **k):
            return clients[name]

    return S(), clients


@pytest.fixture
def cfg():
    return Config(profile="dev", region="ca-central-1", prefix="kr", developer="alice", github_user="Alice",
                  bucket="kr-bucket", runtime_arn=RUNTIME_ARN, stack="kr-alice")


def test_checks_run_together_and_print_in_the_old_order(cfg, capsys):
    session, _clients = _session(Gate(4))
    result = doctor._Result()
    params = doctor._run_checks(session, cfg, "dev", result)
    out = capsys.readouterr().out
    assert result.failures == 0 and "ImageUri" in params
    positions = [out.index(text) for text in ("Runtime kr_runtime", "Stack kr-alice", "Image:", "Upload access",
                                               "Read access to job results")]
    assert positions == sorted(positions)


def test_failures_in_threads_are_counted_and_printed_in_order(cfg, capsys):
    session, clients = _session(Gate(4))
    clients["s3"].replies["put_object"] = RuntimeError("denied")
    result = doctor._Result()
    doctor._run_checks(session, cfg, "dev", result)
    out = capsys.readouterr().out
    assert result.failures == 1
    assert out.index("Image:") < out.index("[FAIL] Upload access for kr exec") < out.index("Read access")


def test_internal_error_in_one_check_does_not_hide_the_others(cfg, capsys, monkeypatch):
    session, _ = _session(Gate(3))

    def boom(*a, **k):
        raise ValueError("bug")

    monkeypatch.setattr(doctor, "_check_log_retention", boom)
    result = doctor._Result()
    doctor._run_checks(session, cfg, "dev", result)
    out = capsys.readouterr().out
    assert "Internal error in a doctor check" in out and "Upload access" in out and result.failures == 1


def test_describe_image_is_called_once_per_image(cfg, monkeypatch):
    session, _clients = _session(Gate(4), runtime_uri="123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-4")
    seen: list[str] = []
    monkeypatch.setattr(doctor, "describe_image", lambda s, uri: seen.append(uri) or uri.rpartition(":")[2])
    doctor._run_checks(session, cfg, "dev", doctor._Result())
    assert sorted(seen) == sorted(set(seen)) and len(seen) == 2


def test_buffered_result_prints_nothing(capsys):
    out = doctor._Result(buffered=True)
    doctor._report("FAIL", "x", "y", out)
    assert capsys.readouterr().out == "" and out.failures == 1 and out.lines == [("FAIL", "x", "y")]
