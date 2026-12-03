"""Dead-job detection must ask the live session before it trusts an old S3 heartbeat.

The S3 copy of the heartbeat can lag far behind the job, so "no heartbeat for 15 min in S3" alone declared
healthy jobs dead. When the session answers, `kr-remote status` decides; when it cannot be reached, the S3
rule stays.
"""

from __future__ import annotations

import time

import pytest
import test_cost_controls as tcc
from test_commands import BASE, FakeRemote, add_job, fan_file

from kiro_remote import commands as c
from kiro_remote import flow
from kiro_remote.config import KrError

ctx = tcc.tc.ctx  # fixtures shared with test_commands.py


def status_reply(**states):
    return [{"id": job_id, "state": state} for job_id, state in states.items()]


class StatusRemote(FakeRemote):
    """Answers `kr-remote status` with the current `listing` (or raises it when it is an Exception)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.listing = []
        self.status_calls = 0

    def run_json(self, command, stdin=None):
        if command.endswith(" status"):
            self.status_calls += 1
            if isinstance(self.listing, Exception):
                raise self.listing
            return self.listing
        return super().run_json(command, stdin)


def start_fan(ctx, monkeypatch, tmp_path):
    ctx.state.touch_session("sess-fan-aaaaaa")
    remote = tcc.use_remote(ctx, monkeypatch, StatusRemote("sess-fan-aaaaaa"))
    s3 = tcc.use_s3(ctx, monkeypatch, tcc.FakeS3())
    return remote, s3


def started_long_ago(ctx, monkeypatch):
    record = ctx.record

    def record_old(*args):
        record(*args)
        ctx.state.jobs[-1].started = time.time() - 7200

    monkeypatch.setattr(ctx, "record", record_old)


def test_a_job_the_session_reports_running_is_not_declared_dead(ctx, monkeypatch, tmp_path, capsys):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    started_long_ago(ctx, monkeypatch)

    def session_says_running(n, clock):
        job = tcc.fan_jobs(ctx)[0]
        remote.listing = status_reply(**{job: "running"})
        s3.objects[f"{BASE}{job}/heartbeat"] = str(int(time.time()) - 5000)  # the lagging S3 copy
        if n == 4:
            tcc.finish(s3, job)

    tcc.Clock(monkeypatch, session_says_running)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.stopped
    assert "looks dead" not in capsys.readouterr().err
    assert remote.status_calls >= 1


def test_a_job_the_session_reports_stopped_is_declared_dead(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    started_long_ago(ctx, monkeypatch)

    def session_says_stopped(n, clock):
        remote.listing = status_reply(**{tcc.fan_jobs(ctx)[0]: "stopped"})

    clock = tcc.Clock(monkeypatch, session_says_stopped)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert clock.sleeps == [c.FAN_POLL_SECONDS]
    assert "looks dead" in capsys.readouterr().err


def test_an_unreachable_session_keeps_the_s3_rule(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    remote.listing = KrError("The connection to the runtime failed")
    started_long_ago(ctx, monkeypatch)
    tcc.Clock(monkeypatch)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert remote.status_calls >= 1
    assert "looks dead" in capsys.readouterr().err


def test_a_job_missing_from_the_status_listing_keeps_the_s3_rule(ctx, monkeypatch, tmp_path):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    remote.listing = status_reply(**{"j-someone-else": "running"})
    started_long_ago(ctx, monkeypatch)
    tcc.Clock(monkeypatch)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1


def test_the_session_is_not_asked_while_the_s3_heartbeat_is_fresh(ctx, monkeypatch, tmp_path):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)

    def finish_later(n, clock):
        s3.objects[f"{BASE}{tcc.fan_jobs(ctx)[0]}/heartbeat"] = str(int(time.time()))
        if n == 2:
            tcc.finish(s3, tcc.fan_jobs(ctx)[0])

    tcc.Clock(monkeypatch, finish_later)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.status_calls == 0


def test_another_job_the_session_reports_running_keeps_the_session(ctx, monkeypatch, tmp_path):
    add_job(ctx, "j20250101-000000-busy", session="sess-fan-aaaaaa")
    ctx.state.jobs[-1].started = time.time() - 7200
    ctx.state.save()
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    remote.listing = status_reply(**{"j20250101-000000-busy": "running"})
    s3.objects[f"{BASE}j20250101-000000-busy/heartbeat"] = str(int(time.time()) - 5000)
    tcc.Clock(monkeypatch, lambda n, clock: [tcc.finish(s3, j) for j in tcc.fan_jobs(ctx) if "busy" not in j])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert not remote.stopped


# ---- kr flow

PREFIX = "agents/users/jane/jobs/j1/"
NOW = 100000.0


class _S3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        import types

        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": types.SimpleNamespace(read=lambda: self.objects[Key].encode())}


def flow_reader(states):
    return flow.S3Reader(_S3({PREFIX + "heartbeat": str(int(NOW - 5000))}), "b", "jane", now=lambda: NOW,
                         session_states=states)


@pytest.mark.parametrize("state", ["running", "finished:0"])
def test_flow_does_not_call_a_job_dead_when_the_session_says_it_lives(state):
    assert flow_reader(lambda: {"j1": state}).read("j1") is None


def test_flow_calls_a_job_dead_when_the_session_says_stopped():
    result = flow_reader(lambda: {"j1": "stopped"}).read("j1")
    assert result.dead and result.exit_code is None


@pytest.mark.parametrize("states", [dict, lambda: {"other": "running"}, None])
def test_flow_keeps_the_s3_rule_when_the_session_cannot_tell(states):
    assert flow_reader(states).read("j1").dead


def test_a_job_the_session_says_is_running_never_gets_a_fix_round_or_a_dead_verdict():
    started = {"k": flow.Started("j1")}
    request = flow.JobRequest(key="k", kind="work", prompt="p")
    polls = []

    def sleep(seconds):
        polls.append(seconds)

    reader = flow_reader(lambda: {"j1": "running"})
    results = flow.wait_for_batch([request], started, reader, sleep, lambda: len(polls) * 60.0, 60.0, 600.0)
    assert not results["k"].dead and "no exit code after" in results["k"].error
