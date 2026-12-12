"""kr wait (r5): old-image report, pool size, session asks off the poll loop with back-off, heartbeat read
skipped for a job that just started, monotonic failure counter."""

from __future__ import annotations

import itertools
import threading
import time
from types import SimpleNamespace

import pytest
from botocore.exceptions import EndpointConnectionError
from test_r4_wait import CountingS3, report
from test_wait import J1, J2, Clock, ctx_for, key

from kiro_remote import aws, wait


def test_finished_job_on_an_old_image_reports_the_output_log_tail(capsys):
    clock = Clock()
    log = "[kr] start\nSummary\nFixed the uploader\n[kr] finished\n"
    s3 = CountingS3(clock, {key(J1, "exit_code"): "0", key(J1, "output.log"): log})
    assert report(s3, [J1], {J1: "finished:0"}, clock) == {J1}
    out = capsys.readouterr().out
    assert "summary: Fixed the uploader" in out and "| [kr] finished" in out
    assert "not found" not in out


def test_old_image_report_costs_one_extra_get_and_no_wait():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code"): "0", key(J1, "output.log"): "x\n"})
    report(s3, [J1], {J1: "finished:0"}, clock)
    assert sum(g.endswith("output.log") for g in s3.gets) == 1


def test_new_runtime_still_settling_does_not_read_output_log():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "0", key(J1, "result-live"): "{}",
                            key(J1, "output.log"): "x\n"})
    assert report(s3, [J1], {J1: "finished:0"}, clock) == set()


def test_new_runtime_after_the_settle_cap_falls_back_to_output_log(capsys):
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "exit_code-live"): "0", key(J1, "result-live"): "{}",
                            key(J1, "output.log"): "Summary\nlast words\n"}, age=1.0)
    ctx, seen, done = ctx_for(s3, [J1]), {}, set()
    for _ in range(14):
        wait._report_new(ctx, s3, "b", [J1], {J1: "finished:0"}, done, 5, clock=clock, first_seen=seen)
        if done:
            break
        clock.sleep(1)
    assert done == {J1} and "last words" in capsys.readouterr().out


def test_client_config_has_a_pool_for_every_parallel_read():
    assert aws.client_config().max_pool_connections >= 32
    assert wait.REPORT_WORKERS <= 32 and aws.POLL_WORKERS * 3 <= 32


def test_fresh_job_does_not_read_the_heartbeat():
    clock = Clock()
    s3 = CountingS3(clock, {})
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t, age=1.0) == "running"
    assert sorted(g.rsplit("/", 1)[1] for g in s3.gets) == ["exit_code", "exit_code-live"]


def test_older_job_reads_the_heartbeat():
    clock = Clock()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t))})
    assert wait.job_state(s3, "b", f"agents/users/ann/jobs/{J1}/", clock.t, age=60.0) == "running"
    assert any(g.endswith("heartbeat-live") for g in s3.gets)


def _stale(s3, clock, remote):
    ctx = ctx_for(s3, ids=(J1, J2))
    ctx.state.jobs = [SimpleNamespace(id=J1, session="s1", started=clock.t - 100)]
    ctx.state.stopped = []
    ctx.state.sessions = [SimpleNamespace(id="s1", started=clock.t - 100, last_used=clock.t)]
    ctx.remote = remote
    return ctx


def test_a_slow_session_ask_does_not_stall_the_other_jobs():
    clock = Clock()
    release = threading.Event()
    s3 = CountingS3(clock, {key(J1, "heartbeat-live"): str(int(clock.t) - 100),
                            key(J2, "exit_code-live"): "0"})

    def remote(session):
        def run_json(cmd):
            release.wait(5)  # a billed cold boot: the poll loop must not wait for it
            return []
        return SimpleNamespace(run_json=run_json)

    try:
        started = time.monotonic()
        code = wait.cmd_wait(_stale(s3, clock, remote), ["aa11", "bb22"], any_job=True, sleep=clock.sleep, clock=clock)
        assert code == 0 and time.monotonic() - started < 3
        assert not release.is_set()
    finally:
        release.set()


def test_session_asks_back_off_20_60_180_seconds():
    clock = Clock()
    s3 = CountingS3(clock, {})
    asked: list[float] = []

    def remote(session):
        asked.append(clock.t)
        return SimpleNamespace(run_json=lambda cmd: [{"id": J1, "state": "running"}])

    ctx = _stale(s3, clock, remote)
    base = clock.t

    def sleep(seconds):
        clock.sleep(seconds)
        s3.objects[key(J1, "heartbeat-live")] = str(int(clock.t) - 100)  # stale, never dead

    s3.objects[key(J1, "heartbeat-live")] = str(int(clock.t) - 100)
    assert wait.cmd_wait(ctx, ["aa11"], timeout_min=8, sleep=sleep, clock=clock) == wait.TIMEOUT_EXIT
    gaps = [b - a for a, b in itertools.pairwise(asked)]
    assert len(asked) >= 4 and asked[0] - base < 2
    assert gaps[0] >= 20 and gaps[1] >= 60 and gaps[2] >= 180


def test_failure_counter_ignores_a_wall_clock_that_steps_back(monkeypatch):
    class Down(CountingS3):
        def get_object(self, Bucket, Key):
            raise EndpointConnectionError(endpoint_url="x")

    mono = [1000.0]
    wall = [2_000_000_000.0]
    monkeypatch.setattr(wait.time, "monotonic", lambda: mono[0])
    monkeypatch.setattr(wait.time, "time", lambda: wall[0])
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        assert len(calls) < 200, "failure counter never reached its limit"
        mono[0] += seconds
        wall[0] -= 5  # a time sync keeps stepping the wall clock back

    with pytest.raises(wait.KrError, match=f"{wait.MAX_READ_FAILURES} times"):
        wait.cmd_wait(ctx_for(Down(Clock()), [J1]), ["aa11"], sleep=sleep)
