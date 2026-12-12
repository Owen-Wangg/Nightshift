"""R3 flow: one read error per poll pass, short poll caps, and a test that failed to start restarts at once."""

from __future__ import annotations

import pytest
from test_flow import FakeS3Jobs, manifest
from test_flow_pipeline import TimedStarter, TimedStore

from kiro_remote import flow as f
from kiro_remote.config import KrError


class BlipReader:
    """Every read of the first `blips` passes fails (an S3 moment hits all jobs at once)."""

    def __init__(self, inner, jobs, blips):
        self.inner, self.jobs, self.blips, self.calls = inner, jobs, blips, 0

    def read(self, job_id):
        self.calls += 1
        if (self.calls - 1) // max(1, self.jobs) < self.blips:
            raise KrError("throttled")
        return self.inner.read(job_id)


def test_wait_for_batch_counts_one_error_per_pass_not_per_job():
    requests = [f.JobRequest(f"w{i}", "work") for i in range(f.MAX_READ_ERRORS + 2)]
    started = {r.key: f.Started("job-" + r.key) for r in requests}
    store = FakeS3Jobs()
    for r in requests:
        store.finished["job-" + r.key] = (0, "")
    reader = BlipReader(store, len(requests), 1)
    done = f.wait_for_batch(requests, started, reader, lambda s: None, lambda: 0.0, 1, 10)
    assert {k: v.exit_code for k, v in done.items()} == {r.key: 0 for r in requests}


def test_wait_for_batch_still_gives_up_after_errors_in_a_row():
    requests = [f.JobRequest(f"w{i}", "work") for i in range(6)]
    started = {r.key: f.Started("job-" + r.key) for r in requests}
    reader = BlipReader(FakeS3Jobs(), len(requests), f.MAX_READ_ERRORS)
    with pytest.raises(KrError):
        f.wait_for_batch(requests, started, reader, lambda s: None, lambda: 0.0, 1, 10)


def test_a_clean_pass_resets_the_error_count():
    requests = [f.JobRequest("x", "work")]
    started = {"x": f.Started("job-x")}
    state = {"n": 0}

    class Alternating:
        def read(self, job_id):
            state["n"] += 1
            if state["n"] % 2:
                raise KrError("throttled")
            return None if state["n"] < 4 * f.MAX_READ_ERRORS else f.JobResult(job_id, 0, "")

    done = f.wait_for_batch(requests, started, Alternating(), lambda s: None, lambda: 0.0, 1, 10)
    assert done["x"].exit_code == 0


def test_pipeline_survives_one_blip_with_many_jobs_running():
    names = [f"t{i}" for i in range(6)]
    tasks = [{"id": n, "branch": f"agent/{n}", "files": [f"{n}/"], "prompt": "p"} for n in names]
    store = TimedStore()
    starter = TimedStarter(store)
    reader = BlipReader(store, 6, 0)
    seen = {"passes": 0}

    class Blip:
        def read(self, job_id):
            reader.calls += 1
            if reader.calls == 3:  # the first pass with all six workers open fails for everyone, once
                seen["passes"] += 1
            if 3 <= reader.calls <= 8:
                raise KrError("throttled")
            return store.read(job_id)

    def sleep(seconds):
        store.now += 1

    state = f.run_flow(manifest(tasks=tasks), 40, starter, Blip(), sleep=sleep, poll=1, monotonic=lambda: store.now)
    assert state.outcome == "integrated"


def test_poll_caps_are_short_and_sleeps_follow_poll_delay():
    assert (f.POLL_FEW_SECONDS, f.POLL_SECONDS) == (2.0, 4.0)
    sleeps: list[float] = []
    store = TimedStore()
    starter = TimedStarter(store, {"plan:-:0": 60})

    def sleep(seconds):
        sleeps.append(seconds)
        store.now += seconds

    f.run_flow(manifest(planner={"prompt": "p"}), 8, starter, store, sleep=sleep, monotonic=lambda: store.now)
    assert sleeps and max(sleeps) <= f.POLL_FEW_SECONDS


def test_a_test_that_failed_to_start_restarts_before_the_slow_worker_ends():
    store = TimedStore()
    starter = TimedStarter(store, {"work:a:0": 1, "work:b:0": 10}, fail_keys={"test:a:0"})

    def sleep(seconds):
        store.now += 1

    state = f.run_flow(manifest(), 30, starter, store, sleep=sleep, poll=1, monotonic=lambda: store.now)
    assert state.outcome == "integrated" and state.fix_rounds == 0
    assert starter.start_tick["test:a:0r1"] < store.finished_at["job-work:b:0"]
    assert [r.key for r in starter.started].count("test:a:0r1") == 1  # taken over by the batch, not started twice
    assert state.start_retries == 1
    assert state.started == len(starter.started)
