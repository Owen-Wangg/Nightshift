"""Regression tests for kr flow state machine bugs found in an audit."""

from __future__ import annotations

import dataclasses

from test_flow import good, manifest, run_to

from kiro_remote import flow as f


def test_unchecked_ownership_is_not_forgotten_when_another_task_forces_a_fix_round():
    state = f.new_state(manifest(), 20)
    state = run_to(state, [good()])
    # Task a's test passes but its changed-file list never finished; task b fails its tests.
    state = f.advance(state, {"test:a:0": f.JobResult("ta", 0, "ok"), "test:b:0": f.JobResult("tb", 1, "x")})
    assert state.phase == "fix" and [r.task for r in state.pending] == ["b"]
    state = run_to(state, [good(), good(), good("KR_REVIEW_DONE")])
    assert state.outcome == "unresolved"
    assert any("[a]" in text and "ownership" in text for text in state.unresolved)


def test_job_cap_in_a_fix_round_still_lists_what_is_unresolved():
    state = f.new_state(manifest(), 7)
    state = run_to(state, [good()])
    state = dataclasses.replace(state, started=7)  # as if earlier rounds used the budget
    state = f.advance(state, {"test:a:0": f.JobResult("ta", 1, "FAILED"),
                              "test:b:0": f.JobResult("tb", 0, "KR_CHANGED_DONE")})
    assert state.outcome == "unresolved" and state.fix_rounds == 0
    assert any("[a]" in text and "tests exited 1" in text for text in state.unresolved)


def test_integration_conflict_marker_fails_even_with_a_done_line():
    state = f.new_state(manifest(), 20)
    state = run_to(state, [good(), good(), good("KR_REVIEW_DONE")])
    assert state.phase == "integrate"
    state = run_to(state, [good("KR_INTEGRATE_CONFLICT agent/b\nKR_INTEGRATE_DONE")])
    assert state.outcome == "integrate-failed"
