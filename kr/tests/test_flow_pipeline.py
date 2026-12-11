"""kr flow pipelining: a job starts as soon as the result it depends on is known, not when the batch is done."""

from __future__ import annotations

import dataclasses

from test_flow import FakeS3Jobs, FakeStarter, manifest

from kiro_remote import flow as f


class TimedStore(FakeS3Jobs):
    """A job store with a clock: a job is readable once `now` has reached its due time."""

    def __init__(self):
        super().__init__()
        self.now = 0
        self.due: dict[str, float] = {}
        self.finished_at: dict[str, int] = {}

    def read(self, job_id):
        if self.now < self.due.get(job_id, 0):
            return None
        self.finished_at.setdefault(job_id, self.now)
        return super().read(job_id)


class TimedStarter(FakeStarter):
    """Jobs take `durations[key]` clock ticks (default 1); None means the job never ends."""

    def __init__(self, store, durations=None, **kwargs):
        super().__init__(store, **kwargs)
        self.durations = durations or {}
        self.start_tick: dict[str, int] = {}

    def start(self, requests):
        out = super().start(requests)
        for request in requests:
            info = out[request.key]
            if info.job_id is None:
                continue
            self.start_tick[request.key] = self.store.now
            length = self.durations.get(request.key, 1)
            self.store.due[info.job_id] = float("inf") if length is None else self.store.now + length
        return out


def run(durations=None, script=None, max_jobs=30, timeout=1000, **changes):
    store = TimedStore()
    starter = TimedStarter(store, durations, script=script)

    def sleep(seconds):
        store.now += 1

    state = f.run_flow(manifest(**changes), max_jobs, starter, store, sleep=sleep, poll=1, timeout=timeout,
                       monotonic=lambda: store.now)
    return state, starter, store


def finish_tick(starter, store, key):
    return store.finished_at["job-" + key]


def test_a_fast_task_is_tested_while_the_slow_worker_still_runs():
    state, starter, store = run({"work:a:0": 1, "work:b:0": 10})
    assert state.outcome == "integrated"
    assert starter.start_tick["test:a:0"] < finish_tick(starter, store, "work:b:0")
    assert starter.start_tick["test:b:0"] >= finish_tick(starter, store, "work:b:0")
    assert starter.batches[:3] == [["work:a:0", "work:b:0"], ["test:a:0"], ["test:b:0"]]
    assert state.started == len(starter.started) == 7 and state.fix_rounds == 0


def test_the_review_starts_only_after_every_test_passed():
    state, starter, store = run({"work:a:0": 1, "work:b:0": 3, "test:a:0": 1, "test:b:0": 8})
    assert state.outcome == "integrated"
    assert starter.start_tick["review:-:0"] >= finish_tick(starter, store, "test:b:0")
    assert starter.start_tick["review:-:0"] >= finish_tick(starter, store, "test:a:0")
    assert [r.kind for r in starter.started].count("review") == 1


def test_a_failed_test_starts_that_tasks_fix_before_the_other_task_is_done():
    state, starter, store = run({"work:a:0": 1, "work:b:0": 10}, script={"test:a:0": (1, "red")})
    assert state.outcome == "integrated" and state.fix_rounds == 1
    assert starter.start_tick["fix:a:1"] < finish_tick(starter, store, "work:b:0")
    assert [k for k in starter.start_tick if k.startswith("fix")] == ["fix:a:1"]
    fix = next(r for r in starter.started if r.key == "fix:a:1")
    assert "red" in fix.prompt and fix.base == "agent/a"
    # a fixed task is tested again as soon as its own fix ends, before b's worker is done
    assert [k for k in starter.start_tick if k.startswith("test")] == ["test:a:0", "test:a:1", "test:b:0"]
    assert starter.start_tick["test:a:1"] < finish_tick(starter, store, "work:b:0")
    assert state.started == len(starter.started) == 9
    assert not any("not used" in row.note for row in state.rows)


def test_a_failed_worker_gets_its_fix_while_the_other_one_is_tested():
    state, starter, store = run({"work:b:0": 10}, script={"work:a:0": (1, "crash")})
    assert state.outcome == "integrated"
    assert starter.start_tick["fix:a:1"] < finish_tick(starter, store, "work:b:0")
    assert next(r for r in starter.started if r.key == "fix:a:1").base == manifest().base  # nothing was pushed


def test_early_fixes_still_obey_max_fix_rounds():
    state, starter, _ = run(script={"test:a:0": (1, "red"), "test:a:1": (1, "red"), "test:a:2": (1, "red")},
                            max_fix_rounds=1)
    assert state.outcome == "unresolved" and state.fix_rounds == 1
    assert [r.key for r in starter.started if r.kind == "fix"] == ["fix:a:1"]
    assert not any(r.kind == "review" for r in starter.started)
    state, starter, _ = run(script={"test:a:0": (1, "red")}, max_fix_rounds=0)
    assert state.outcome == "unresolved" and not any(r.kind == "fix" for r in starter.started)


def test_review_findings_still_start_the_fix_round_counted_in_python():
    review = "KR_FINDING a: rename it\nKR_REVIEW_DONE"
    state, starter, _ = run(script={"review:-:0": (0, review)})
    assert state.outcome == "integrated" and state.fix_rounds == 1
    assert [r.key for r in starter.started if r.kind == "fix"] == ["fix:a:1"]
    assert [r.key for r in starter.started if r.kind == "review"] == ["review:-:0", "review:-:1"]


def batch_only(durations, script, max_jobs):
    """The result of the same flow run one whole batch at a time (the loop run_flow had before pipelining)."""
    store = TimedStore()
    starter = TimedStarter(store, durations, script=script)
    state = f.new_state(manifest(), max_jobs, nonce="0123456789abcdef")
    while state.outcome is None:
        started = starter.start(state.pending)
        results = f.wait_for_batch(state.pending, started, store, lambda s: setattr(store, "now", store.now + 1),
                                   lambda: store.now, 1, 1000)
        state = f.advance(state, results)
    return state


def test_an_early_job_never_passes_the_job_cap_and_ends_like_the_batch_flow():
    durations, script = {"work:b:0": 5}, {"test:a:0": (1, "red"), "review:-:0": (0, "KR_REVIEW_DONE")}
    for cap in range(7, 14):
        state, starter, _ = run(durations, script=script, max_jobs=cap)
        reference = batch_only(durations, script, cap)
        assert state.started == len(starter.started) <= cap
        assert (state.outcome, state.started, state.fix_rounds) == (
            reference.outcome, reference.started, reference.fix_rounds), cap
    state, _, _ = run(durations, script=script, max_jobs=7)
    assert state.outcome == "unresolved" and state.started == 4


def test_the_cap_also_limits_early_tests():
    for cap in (7, 8):
        state, starter, _ = run({"work:a:0": 1, "work:b:0": 6}, max_jobs=cap)
        assert state.outcome == "integrated" and len(starter.started) == state.started == 7


def test_a_job_started_early_and_not_used_is_counted_and_shown():
    # b never ends and times out, so the flow stops on it; a's test and fix had been started by then.
    state, starter, _ = run({"work:b:0": None}, script={"test:a:0": (1, "red")}, timeout=30)
    assert state.outcome == "unresolved" and "[b]" in state.unresolved[0]
    assert [r.key for r in starter.started if r.kind == "fix"] == ["fix:a:1"]
    assert state.started == len(starter.started) == 5
    unused = [row for row in state.rows if row.note == "started early, not used"]
    assert [row.step for row in unused] == ["test", "fix", "test"]
    assert "Jobs started: 5 of 30" in f.format_summary(state)


def test_a_job_that_does_not_start_early_is_a_failure_like_in_a_batch():
    store = TimedStore()
    starter = TimedStarter(store, fail_keys={"test:a:0"})
    state = f.run_flow(manifest(), 30, starter, store, sleep=lambda s: setattr(store, "now", store.now + 1))
    assert state.outcome == "integrated"
    # the test of a is started again without a fix round (the same rule as for a whole batch)
    assert state.fix_rounds == 0 and [r.key for r in starter.started if r.kind == "test"].count("test:a:0r1") == 1


def test_a_request_that_differs_from_the_early_one_is_started_again():
    store = TimedStore()
    starter = TimedStarter(store)
    pipeline = f._Pipeline(starter, store, lambda s: setattr(store, "now", store.now + 1), lambda: store.now, 1, 100)
    state = f.new_state(manifest(), 30, nonce="0123456789abcdef")
    state = f.advance(state, pipeline.run_batch(state))  # the tests of both tasks were started early
    assert state.phase == "test" and [r.key for r in starter.started if r.kind == "test"] == ["test:a:0", "test:b:0"]
    changed = dataclasses.replace(state.pending[0], command="other command")
    state = dataclasses.replace(state, pending=(changed, state.pending[1]))
    pipeline.run_batch(state)
    tests = [(r.key, r.command) for r in starter.started if r.kind == "test"]
    assert len(tests) == 3 and tests[2] == ("test:a:0", "other command")  # b's early test was taken over
    assert len(pipeline.leftovers) == 1 and pipeline.with_leftovers(state).started == state.started + 1


def test_on_finish_gets_the_id_of_every_job_that_ends():
    store = TimedStore()
    starter = TimedStarter(store)
    done = []
    state = f.run_flow(manifest(), 30, starter, store, sleep=lambda s: setattr(store, "now", store.now + 1),
                       on_finish=done.append)
    assert state.outcome == "integrated" and sorted(done) == sorted("job-" + r.key for r in starter.started)
