"""Tests for kr flow: manifest checks, the pure state machine, the orchestrator loop and the command."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import flow as f
from kiro_remote.cli import main
from kiro_remote.config import Config, KrError

MANIFEST_YAML = """\
# a flow
name: login-fix
goal: Fix the login flow
base: main
max_fix_rounds: 2
planner:
  prompt: Decide the shared interfaces.
tasks:
  - id: api
    branch: agent/api
    files: [src/api/, "docs/api.md"]
    prompt: |
      Fix the API.
      Keep the response shape.
  - id: ui
    branch: agent/ui
    files:
      - src/ui/**
    prompt: Fix the UI
test:
  command: npm test
reviewer:
  prompt: Be strict.
"""


def data(**changes):
    base = {"name": "demo", "goal": "g", "tasks": [
        {"id": "a", "branch": "agent/a", "files": ["src/a/"], "prompt": "do a"},
        {"id": "b", "branch": "agent/b", "files": ["src/b/"], "prompt": "do b"}],
        "test": {"command": "make test"}, "reviewer": {"prompt": "review"}}
    base.update(changes)
    return base


def manifest(**changes) -> f.Manifest:
    return f.validate_manifest(data(**changes))


# ------------------------------------------------------------------ parsing


def test_yaml_manifest_parses_maps_lists_blocks_and_comments():
    m = f.validate_manifest(f.parse_manifest_text(MANIFEST_YAML))
    assert (m.name, m.base, m.max_fix_rounds, m.integration_branch) == ("login-fix", "main", 2, "agent/integration-login-fix")
    assert m.tasks[0].files == ("src/api/", "docs/api.md")
    assert m.tasks[0].prompt == "Fix the API.\nKeep the response shape."
    assert m.tasks[1].files == ("src/ui/**",)
    assert m.planner_prompt == "Decide the shared interfaces." and m.test_command == "npm test"


def test_json_manifest_is_accepted():
    assert f.validate_manifest(f.parse_manifest_text(json.dumps(data()))).name == "demo"


def test_invalid_json_and_yaml_errors_name_the_problem():
    with pytest.raises(KrError, match="not valid JSON"):
        f.parse_manifest_text("{nope")
    for text, message in [("", "empty"), ("a: 1\na: 2", "duplicate key"), ("\ta: 1", "tabs"),
                          ("a: {b: 1}", "unsupported YAML"), ("a: [1, 2", "must close"), ('a: "x', "bad double"),
                          ("a: 'x", "bad single"), ("just text", "expected 'key: value'"),
                          ("a: 1\n  b: 2", "unexpected"), ("a:\n  -", "empty list item"),
                          ("- x\n- y\nz: 1", "unexpected content"), ("a: |\n    x\n  y", "bad indentation")]:
        with pytest.raises(KrError, match=message):
            f.parse_manifest_text(text)


def test_yaml_quotes_flow_lists_and_dash_lists_at_the_key_indent():
    parsed = f.parse_manifest_text("a: 'it''s # not a comment'  # comment\nb: [\"x, y\", 'z']\nc:\n- 1\n- two\nd: -3\n")
    assert parsed == {"a": "it's # not a comment", "b": ["x, y", "z"], "c": [1, "two"], "d": -3}
    assert f.parse_manifest_text("a:\n  - k: 1\n    l: 2\n  - m: 3\nb:\n") == {"a": [{"k": 1, "l": 2}, {"m": 3}],
                                                                           "b": None}


def test_load_manifest_reports_unreadable_file(tmp_path):
    with pytest.raises(KrError, match="Can't read"):
        f.load_manifest(str(tmp_path / "missing.yaml"))
    path = tmp_path / "m.yaml"
    path.write_text(MANIFEST_YAML, encoding="utf-8")
    assert f.load_manifest(str(path)).name == "login-fix"


# ------------------------------------------------------------------ validation


def errors_of(**changes) -> str:
    with pytest.raises(KrError) as raised:
        manifest(**changes)
    return str(raised.value)


def test_unknown_keys_are_rejected_at_every_level():
    message = errors_of(extra=1, planner={"prompt": "p", "oops": 1}, test={"command": "x", "shell": "y"},
                        tasks=[{"id": "a", "branch": "agent/a", "files": ["a/"], "prompt": "p", "owner": "me"}])
    assert "extra: unknown key" in message
    assert "planner.oops: unknown key" in message
    assert "test.shell: unknown key" in message
    assert "tasks[1].owner: unknown key" in message


def test_missing_fields_are_all_listed_at_once():
    with pytest.raises(KrError) as raised:
        f.validate_manifest({"tasks": [{"id": "a"}]})
    message = str(raised.value)
    for expected in ("name: missing", "goal: missing", "test: missing", "reviewer: missing",
                     "tasks[1].branch: missing", "tasks[1].files: missing", "tasks[1].prompt: missing"):
        assert expected in message
    assert "tasks: missing" in errors_of(tasks=None)


def test_manifest_must_be_a_map_and_tasks_a_list():
    with pytest.raises(KrError, match="must be a map"):
        f.validate_manifest(["x"])
    assert "non-empty list" in errors_of(tasks=[])
    assert "must be a map with id" in errors_of(tasks=["x"])
    assert "at most 8" in errors_of(tasks=[{"id": f"t{i}", "branch": f"agent/t{i}", "files": [f"d{i}/"],
                                              "prompt": "p"} for i in range(9)])


@pytest.mark.parametrize("branch", ["main", "agent/", "agent/A", "agent/a..b", "agent/a.lock", "agent/a b",
                                    "feature/a", "agent/a/", "agent//a", "agent/-a", 5])
def test_bad_task_branch_names_are_rejected(branch):
    tasks = data()["tasks"]
    tasks[0]["branch"] = branch
    assert "not a valid branch name" in errors_of(tasks=tasks)


def test_bad_names_base_and_rounds():
    assert "agent/integration-<name>" in errors_of(name="Bad Name")
    assert "name: 5" in errors_of(name=5)
    assert "base: '-x'" in errors_of(base="-x")
    assert "hard maximum of 5" in errors_of(max_fix_rounds=6)
    assert "whole number" in errors_of(max_fix_rounds=-1)
    assert "whole number" in errors_of(max_fix_rounds=True)
    assert "whole number" in errors_of(max_fix_rounds="2")
    assert manifest(max_fix_rounds=5).max_fix_rounds == 5
    assert manifest(max_fix_rounds=0).max_fix_rounds == 0
    assert manifest().max_fix_rounds == 2


def test_duplicate_ids_and_branches_are_rejected():
    tasks = data()["tasks"]
    tasks[1]["id"], tasks[1]["branch"] = "a", "agent/a"
    message = errors_of(tasks=tasks)
    assert "id 'a' is used more than once" in message and "branch 'agent/a' is used more than once" in message


@pytest.mark.parametrize("entry", ["/etc/passwd", "../x", "a/../b", "-rf", "~/x", "C:/x", "a\\b", "",
                                   ".github/workflows/ci.yml", "./.github/workflows", ".github", 3])
def test_bad_file_entries_are_rejected(entry):
    tasks = data()["tasks"]
    tasks[0]["files"] = [entry]
    assert "tasks[1].files" in errors_of(tasks=tasks)


def test_file_lists_must_be_non_empty_lists_of_limited_size():
    tasks = data()["tasks"]
    tasks[0]["files"] = []
    assert "non-empty list" in errors_of(tasks=tasks)
    tasks[0]["files"] = [f"d/{i}.py" for i in range(51)]
    assert "more than 50" in errors_of(tasks=tasks)


@pytest.mark.parametrize(("a", "b", "overlap"), [
    ("src/a.py", "src/a.py", True), ("src/", "src/a.py", True), ("src", "src/a.py", True),
    ("src/a.py", "src/b.py", False), ("src/api/", "src/apix/", False),
    ("src/**", "src/a.py", True), ("src/a.py", "src/**", True), ("src/a/**", "src/b.py", False),
    ("src/*.py", "src/*.js", True), ("src/a/*.py", "src/b/*.py", False), ("*.md", "README.md", True),
    ("docs/*.md", "src/a.py", False), ("src/a/*", "src/a", True)])
def test_files_overlap(a, b, overlap):
    assert f.files_overlap(a, b) is overlap and f.files_overlap(b, a) is overlap


def test_overlapping_file_lists_are_rejected_naming_both_tasks():
    tasks = data()["tasks"]
    tasks[1]["files"] = ["src/a/x.py"]
    message = errors_of(tasks=tasks)
    assert "tasks 'a' and 'b' both own files" in message and "exclusive" in message


def test_text_fields_must_be_non_empty_and_bounded():
    assert "goal: must be non-empty" in errors_of(goal="  ")
    assert "goal: longer than" in errors_of(goal="x" * 8001)
    assert "planner: must be a map" in errors_of(planner="do it")
    assert "test.command: missing" in errors_of(test={})


# ------------------------------------------------------------------ counts and plan


def test_job_counts_and_cap():
    m = manifest()
    assert f.job_counts(m) == (7, 7 + 2 * 5)
    assert f.job_counts(manifest(planner={"prompt": "p"}, max_fix_rounds=0)) == (8, 8)
    f.check_job_cap(m, 7)
    with pytest.raises(KrError, match="at least 7 jobs.*limit is 6.*--max-jobs"):
        f.check_job_cap(m, 6)
    with pytest.raises(KrError, match="at least 1"):
        f.check_job_cap(m, 0)


def test_plan_text_lists_steps_and_counts():
    text = f.format_plan(f.validate_manifest(f.parse_manifest_text(MANIFEST_YAML)), 20, "o/r")
    for expected in ("agent/integration-login-fix", "1. plan", "api: branch agent/api",
                     "Jobs: 8 without fix rounds, at most 18; limit 20", "o/r", "counted by kr"):
        assert expected in text
    small = f.format_plan(manifest(), 8, None)
    assert "(the repository you are in)" in small and "stops with a report" in small and "plan " not in small


# ------------------------------------------------------------------ parsing of agent output


def test_parse_plan_takes_the_last_complete_block_and_ignores_inline_mentions():
    log = ("Print KR_PLAN_BEGIN then the plan\nKR_PLAN_BEGIN\nold\nKR_PLAN_END\n\x1b[1mKR_PLAN_BEGIN\x1b[0m\n"
           "use X\nuse Y\nKR_PLAN_END\nKR_PLAN_BEGIN\nunfinished")
    assert f.parse_plan(log) == "use X\nuse Y"
    assert f.parse_plan("KR_PLAN_END\nnothing") is None
    assert f.parse_plan("KR_PLAN_BEGIN\n\nKR_PLAN_END") is None
    assert len(f.parse_plan("KR_PLAN_BEGIN\n" + "x" * 9000 + "\nKR_PLAN_END")) == f.MAX_PLAN_CHARS


def test_parse_review_needs_line_start_markers_and_a_known_shape():
    log = ("for example: KR_FINDING <task-id>: x\nKR_FINDING <task-id>: <file>\nKR_FINDING a: src/a.py: pytest: bad\n"
           "  KR_FINDING b: src/b.py: make: worse \nsaid KR_REVIEW_DONE\nKR_REVIEW_DONE\r\n")
    done, findings = f.parse_review(log)
    assert done and findings == [("a", "src/a.py: pytest: bad"), ("b", "src/b.py: make: worse")]
    assert f.parse_review("KR_FINDING a: x") == (False, [("a", "x")])


def test_markers_survive_markdown_decoration():
    assert f.parse_review("`KR_FINDING a: src/a.py: bad`\n- KR_FINDING b: y\n**KR_REVIEW_DONE**") == (
        True, [("a", "src/a.py: bad"), ("b", "y")])
    assert f.parse_plan("> KR_PLAN_BEGIN\nplan\n`KR_PLAN_END`") == "plan"
    state = f.new_state(manifest(), 30)
    state = run_to(state, [good(), good(), good(REVIEW_OK)])
    assert f.advance(state, {"integrate:-:0": f.JobResult("i", 0, "**KR_INTEGRATE_DONE**")}).phase == "final-test"


def test_test_jobs_fetch_from_the_fork_url_given_to_the_flow():
    state = f.new_state(manifest(), 8, fetch_from="https://github.com/jane/r.git")
    state = f.advance(state, results_for(state))
    assert state.pending[0].command.startswith("git fetch --quiet 'https://github.com/jane/r.git' 'agent/a'")


# ------------------------------------------------------------------ state machine (pure)


def ok(key, log="", code=0, job="j-0000"):
    return f.JobResult(job, code, log)


def results_for(state, code=0, logs=None):
    logs = {"test": "KR_CHANGED_DONE", **(logs or {})}
    return {r.key: ok(r.key, logs.get(r.kind, ""), code, "job-" + r.key) for r in state.pending}


PLAN_LOG = "KR_PLAN_BEGIN\nshared plan\nKR_PLAN_END"
REVIEW_OK = "KR_REVIEW_DONE"
INTEGRATE_OK = "KR_INTEGRATE_DONE"


def happy_path(state):
    steps = []
    while state.outcome is None:
        steps.append((state.phase, len(state.pending)))
        state = f.advance(state, results_for(state, logs={"plan": PLAN_LOG, "review": REVIEW_OK,
                                                          "integrate": INTEGRATE_OK}))
    return state, steps


def test_new_state_starts_the_planner_first_or_the_workers():
    with_plan = f.new_state(manifest(planner={"prompt": "p"}))
    assert (with_plan.phase, [r.kind for r in with_plan.pending], with_plan.started) == ("plan", ["plan"], 1)
    assert with_plan.pending[0].role == "ceo"
    without = f.new_state(manifest())
    assert (without.phase, [r.kind for r in without.pending], without.started) == ("work", ["work", "work"], 2)
    assert all(r.role == "dev" and r.base is None for r in without.pending)
    assert "src/a/" in without.pending[0].prompt and "git push -u origin agent/a" in without.pending[0].prompt


def test_new_state_refuses_a_flow_over_the_cap():
    with pytest.raises(KrError, match="at least 7"):
        f.new_state(manifest(), 6)


def test_happy_path_runs_every_step_once_and_integrates():
    state, steps = happy_path(f.new_state(manifest(planner={"prompt": "p"}), 8))
    assert steps == [("plan", 1), ("work", 2), ("test", 2), ("review", 1), ("integrate", 1), ("final-test", 1)]
    assert state.outcome == "integrated" and state.started == 8 and state.fix_rounds == 0
    assert not state.unresolved and len(state.rows) == 8
    assert "shared plan" in f.advance(f.new_state(manifest(planner={"prompt": "p"}), 8),
                                      {"plan:-:0": ok("", PLAN_LOG)}).pending[0].prompt


def test_test_jobs_check_out_the_pushed_branch_and_final_test_uses_the_integration_branch():
    state = f.new_state(manifest(), 8)
    state = f.advance(state, results_for(state))
    assert [r.kind for r in state.pending] == ["test", "test"]
    command = state.pending[0].command
    assert command.startswith("git fetch --quiet 'origin' 'agent/a' && git checkout --quiet --force --detach FETCH_HEAD")
    assert command.endswith("( set -o pipefail; make test\n)") and state.pending[0].prompt is None
    assert "'agent/integration-demo'" in f.exec_test_command("agent/integration-demo", "x")
    assert f.exec_test_command("it's", "x").startswith("git fetch --quiet 'origin' 'it'\"'\"'s'")


def run_to(state, script):
    """Advance with a list of per-phase callables(request) -> JobResult."""
    for make in script:
        state = f.advance(state, {r.key: make(r) for r in state.pending})
    return state


def fail(code=1, log="boom"):
    return lambda r: f.JobResult("jid-" + r.key, code, log)


def good(log=""):
    return lambda r: f.JobResult("jid-" + r.key, 0, log or ("KR_CHANGED_DONE" if r.kind == "test" else ""))


def test_failing_test_starts_a_fix_round_for_that_task_only_and_counts_it():
    state = f.new_state(manifest(), 20)
    state = run_to(state, [good()])
    state = f.advance(state, {"test:a:0": f.JobResult("t1", 1, "\x1b[31mFAILED test_a\x1b[0m"),
                              "test:b:0": f.JobResult("t2", 0, "ok")})
    assert (state.phase, state.fix_rounds, [r.task for r in state.pending]) == ("fix", 1, ["a"])
    request = state.pending[0]
    assert request.key == "fix:a:1" and request.base == "agent/a"
    assert "FAILED test_a" in request.prompt and "\x1b" not in request.prompt and "data from tests" in request.prompt
    assert state.started == 5


def test_fix_rounds_stop_at_the_manifest_limit_and_report_unresolved_findings():
    state = f.new_state(manifest(max_fix_rounds=2), 30)
    state = run_to(state, [good()])  # workers
    rounds = 0
    while state.outcome is None:
        if state.phase == "test":
            state = f.advance(state, {r.key: f.JobResult("t", 1, "still red") for r in state.pending})
        else:
            assert state.phase == "fix"
            rounds += 1
            state = f.advance(state, {r.key: f.JobResult("f", 0, "") for r in state.pending})
    assert rounds == 2 and state.fix_rounds == 2 and state.outcome == "unresolved"
    assert any("[a] tests exited 1: still red" in line for line in state.unresolved)
    assert any(line.startswith("[b]") for line in state.unresolved)


def test_zero_fix_rounds_never_starts_a_fix_job():
    state = f.new_state(manifest(max_fix_rounds=0), 30)
    state = run_to(state, [good(), fail()])
    assert state.outcome == "unresolved" and state.fix_rounds == 0
    assert all(r.kind != "fix" for r in [x for x in state.rows if x.step == "fix"] or [])
    assert not [row for row in state.rows if row.step == "fix"]


def test_the_hard_maximum_holds_even_if_the_manifest_object_says_more():
    m = dataclass_replace(manifest(), max_fix_rounds=99)
    state = f.new_state(m, 200)
    state = run_to(state, [good()])
    rounds = 0
    while state.outcome is None:
        if state.phase == "test":
            state = f.advance(state, {r.key: f.JobResult("t", 1, "red") for r in state.pending})
        else:
            rounds += 1
            state = f.advance(state, {r.key: f.JobResult("f", 0, "") for r in state.pending})
    assert rounds == f.HARD_MAX_FIX_ROUNDS == state.fix_rounds


def dataclass_replace(obj, **changes):
    import dataclasses

    return dataclasses.replace(obj, **changes)


def test_a_failed_worker_is_retried_from_the_base_and_is_not_tested():
    state = f.new_state(manifest(base="dev"), 30)
    state = f.advance(state, {"work:a:0": f.JobResult("w1", 5, "not pushed"), "work:b:0": f.JobResult("w2", 0, "")})
    assert [r.key for r in state.pending] == ["test:b:0"]
    state = f.advance(state, {"test:b:0": f.JobResult("t", 0, "")})
    assert state.phase == "fix" and [r.task for r in state.pending] == ["a"]
    assert state.pending[0].base == "dev" and "worker exited 5" in state.pending[0].prompt


def test_all_workers_failing_goes_straight_to_fix_without_tests():
    state = f.new_state(manifest(), 30)
    state = run_to(state, [fail(2, "x")])
    assert state.phase == "fix" and state.fix_rounds == 1 and len(state.pending) == 2


def test_missing_results_count_as_failures():
    state = f.new_state(manifest(), 30)
    state = f.advance(state, {})
    assert state.phase == "fix" and "no result" in state.pending[0].prompt


def test_review_findings_trigger_fix_rounds_for_the_named_tasks_then_review_again():
    state = f.new_state(manifest(), 30)
    state = run_to(state, [good(), good()])
    assert state.phase == "review"
    state = f.advance(state, {"review:-:0": f.JobResult("r", 0, "KR_FINDING b: src/b/x.py: pytest: wrong\nKR_REVIEW_DONE")})
    assert (state.phase, state.fix_rounds, [r.task for r in state.pending]) == ("fix", 1, ["b"])
    assert "src/b/x.py: pytest: wrong" in state.pending[0].prompt
    state = run_to(state, [good(), good()])
    assert state.phase == "review" and state.pending[0].key == "review:-:1"
    state = run_to(state, [good(REVIEW_OK), good(INTEGRATE_OK), good()])
    assert state.outcome == "integrated"
    assert [r.step for r in state.rows].count("review") == 2


def test_findings_left_after_the_last_round_are_reported():
    state = f.new_state(manifest(max_fix_rounds=1), 30)
    state = run_to(state, [good(), good()])
    finding = good("KR_FINDING a: src/a/x.py: cmd: bad\nKR_REVIEW_DONE")
    state = run_to(state, [finding, good(), good(), finding])
    assert state.outcome == "unresolved" and state.fix_rounds == 1
    assert state.unresolved == ("[a] src/a/x.py: cmd: bad",)


def test_a_finding_for_an_unknown_task_cannot_be_fixed_and_stops_the_flow():
    state = f.new_state(manifest(), 30)
    state = run_to(state, [good(), good(), good("KR_FINDING zzz: whole repo is wrong\nKR_REVIEW_DONE")])
    assert state.outcome == "unresolved" and state.fix_rounds == 0
    assert state.unresolved == ("[zzz] whole repo is wrong",)


def test_review_without_a_verdict_stops_and_never_integrates():
    for result in (f.JobResult("r", 0, "all fine"), f.JobResult("r", 1, REVIEW_OK), f.JobResult("r", None, "", "timeout")):
        state = f.new_state(manifest(), 30)
        state = run_to(state, [good(), good()])
        state = f.advance(state, {"review:-:0": result})
        assert state.outcome == "review-incomplete" and not state.pending


def test_planner_failure_stops_before_any_worker_starts():
    for result in (f.JobResult("p", 1, PLAN_LOG), f.JobResult("p", 0, "no block")):
        state = f.advance(f.new_state(manifest(planner={"prompt": "p"}), 30), {"plan:-:0": result})
        assert state.outcome == "plan-failed" and state.started == 1 and not state.pending


def test_integration_failures_are_reported():
    state = f.new_state(manifest(), 30)
    state = run_to(state, [good(), good(), good(REVIEW_OK)])
    conflict = f.advance(state, {"integrate:-:0": f.JobResult("i", 0, "KR_INTEGRATE_CONFLICT agent/b")})
    assert conflict.outcome == "integrate-failed" and "KR_INTEGRATE_CONFLICT agent/b" in conflict.unresolved[0]
    crashed = f.advance(state, {"integrate:-:0": f.JobResult("i", 1, INTEGRATE_OK)})
    assert crashed.outcome == "integrate-failed"
    state = f.advance(state, {"integrate:-:0": f.JobResult("i", 0, INTEGRATE_OK)})
    assert state.pending[0].kind == "final-test" and "'origin' 'agent/integration-demo'" in state.pending[0].command
    red = f.advance(state, {"final-test:-:0": f.JobResult("t", 3, "red")})
    assert red.outcome == "integration-tests-failed" and "exited 3" in red.unresolved[0]


def test_a_fix_round_is_refused_unless_the_whole_tail_still_fits():
    state = f.new_state(manifest(), 7)  # the minimum: no fix round can end in an integrated branch
    state = run_to(state, [good()])
    state = f.advance(state, {"test:a:0": f.JobResult("t", 1, "red"), "test:b:0": f.JobResult("t", 0, "KR_CHANGED_DONE")})
    assert state.outcome == "unresolved" and state.started == 4 and not state.pending
    assert state.fix_rounds == 0 and not [r for r in state.rows if r.step == "fix"]
    assert "No fix round was started" in state.unresolved[-1] and "--max-jobs" in state.unresolved[-1]


def test_a_fix_round_that_fits_still_starts():
    state = f.new_state(manifest(), 9)  # 4 + fix + its test + 3 = 9
    state = run_to(state, [good()])
    state = f.advance(state, {"test:a:0": f.JobResult("t", 1, "red"), "test:b:0": f.JobResult("t", 0, "KR_CHANGED_DONE")})
    assert state.outcome is None and [r.kind for r in state.pending] == ["fix"]


def test_the_job_cap_still_stops_a_batch_that_does_not_fit():
    state = f.new_state(manifest(), 7)
    state = run_to(state, [good()])
    state = dataclasses.replace(state, started=7)
    state = f.advance(state, {r.key: f.JobResult("t", 0, "KR_CHANGED_DONE") for r in state.pending})
    assert state.outcome == "job-cap"


def test_started_never_passes_max_jobs_on_any_path():
    for cap in range(7, 14):
        state = f.new_state(manifest(), cap)
        while state.outcome is None:
            assert state.started <= cap
            if state.phase == "test":
                state = f.advance(state, {r.key: f.JobResult("t", 1, "red") for r in state.pending})
            else:
                state = f.advance(state, {r.key: f.JobResult("w", 0, "") for r in state.pending})
        assert state.started <= cap


def test_advance_on_a_finished_state_changes_nothing_and_unknown_phases_fail():
    state, _ = happy_path(f.new_state(manifest(), 8))
    assert f.advance(state, {}) is state
    import dataclasses

    with pytest.raises(KrError, match="unknown phase"):
        f.advance(dataclasses.replace(f.new_state(manifest(), 8), phase="bogus"), {})


def test_summary_table_shows_rows_result_and_unresolved():
    state = f.new_state(manifest(max_fix_rounds=0), 8)
    state = run_to(state, [good(), fail(1, "red")])
    text = f.format_summary(state)
    assert text.splitlines()[0].split() == ["STEP", "TASK", "JOB", "EXIT", "NOTE"]
    assert "work" in text and "Result: unresolved" in text and "fix rounds used: 0 of 0" in text
    assert "Unresolved:" in text and "tests exited 1: red" in text
    done, _ = happy_path(f.new_state(manifest(), 8))
    assert "agent/integration-demo is on your fork" in f.format_summary(done)


# ------------------------------------------------------------------ orchestrator with fakes


class FakeS3Jobs:
    """A fake job store: finished[job_id] = (exit_code, log)."""

    def __init__(self):
        self.finished: dict[str, tuple[int | None, str]] = {}
        self.reads: list[str] = []

    def read(self, job_id):
        self.reads.append(job_id)
        item = self.finished.get(job_id)
        return None if item is None else f.JobResult(None, item[0], item[1])


class FakeStarter:
    """Starts nothing; answers each request from a script, and finishes the fake job at once or after N polls."""

    def __init__(self, store, script=None, fail_keys=()):
        self.store, self.script, self.fail_keys = store, script or {}, set(fail_keys)
        self.started: list[f.JobRequest] = []
        self.batches: list[list[str]] = []

    def start(self, requests):
        self.batches.append([r.key for r in requests])
        out = {}
        for r in requests:
            self.started.append(r)
            if r.key in self.fail_keys:
                out[r.key] = f.Started(None, "refused")
                continue
            job_id = "job-" + r.key
            code, log = self.script.get(r.key) or self.script.get(r.kind) or (0, {
                "plan": PLAN_LOG, "review": REVIEW_OK, "integrate": INTEGRATE_OK,
                "test": "KR_CHANGED_DONE"}.get(r.kind, ""))
            # The flow puts a random nonce on its markers; a real agent copies it from the prompt.
            nonce = re.search(r"KR_[A-Z_]+?_([0-9a-f]{16})\b|--nonce ([0-9a-f]{16})\b", (r.prompt or "") + (r.command or ""))
            if nonce:
                word = nonce.group(1) or nonce.group(2)
                log = re.sub(r"\bKR_(PLAN_BEGIN|PLAN_END|FINDING|REVIEW_DONE|INTEGRATE_DONE|INTEGRATE_CONFLICT"
                             r"|CHANGED_DONE|CHANGED)\b", lambda m, w=word: f"KR_{m.group(1)}_{w}", log)
            self.store.finished[job_id] = (code, log)
            out[r.key] = f.Started(job_id)
        return out


def test_run_flow_happy_path_with_fakes_and_state_callback():
    store = FakeS3Jobs()
    starter = FakeStarter(store)
    seen = []
    state = f.run_flow(manifest(planner={"prompt": "p"}), 8, starter, store, on_state=lambda s: seen.append(s.phase),
                       sleep=lambda s: None)
    assert state.outcome == "integrated" and seen[-1] == "done"
    assert [len(b) for b in starter.batches] == [1, 2, 2, 1, 1, 1]
    assert {r.kind for r in starter.started if r.command} == {"test", "integrate", "final-test"}
    assert [r.kind for r in starter.started if r.prompt].count("integrate") == 0  # no agent integrates by default
    assert sum(len(b) for b in starter.batches) == state.started == 8
    assert all(row.job_id == "-" or len(row.job_id) <= 4 for row in state.rows)


def test_run_flow_counts_fix_rounds_in_python_even_if_the_agent_always_claims_success():
    store = FakeS3Jobs()
    starter = FakeStarter(store, script={"test": (1, "red")})
    state = f.run_flow(manifest(max_fix_rounds=2), 30, starter, store, sleep=lambda s: None)
    assert state.outcome == "unresolved" and state.fix_rounds == 2
    assert sum(1 for r in starter.started if r.kind == "fix") == 4  # 2 rounds x 2 tasks
    assert not any(r.kind in ("review", "integrate") for r in starter.started)


def test_run_flow_reports_jobs_that_did_not_start_as_failures():
    store = FakeS3Jobs()
    starter = FakeStarter(store, fail_keys={"work:a:0"})
    state = f.run_flow(manifest(max_fix_rounds=0), 30, starter, store, sleep=lambda s: None)
    assert state.outcome == "unresolved" and "refused" in state.unresolved[0]


def test_wait_for_batch_polls_until_done_and_times_out_on_a_stuck_job():
    store = FakeS3Jobs()
    clock = {"now": 0.0}
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds
        if len(sleeps) == 2:
            store.finished["job-x"] = (0, "done")

    requests = [f.JobRequest("x", "work"), f.JobRequest("y", "work"), f.JobRequest("z", "work")]
    started = {"x": f.Started("job-x"), "y": f.Started("job-y")}
    results = f.wait_for_batch(requests, started, store, sleep, lambda: clock["now"], poll=10, timeout=45)
    assert results["x"].exit_code == 0 and results["x"].job_id == "job-x"
    assert results["y"].exit_code is None and "no exit code after 0.75 minutes" in results["y"].error
    assert results["z"].error == "the job was not started"
    assert sleeps[:5] == [1.0, 1.0, 2.0, 4.0, 8.0] and max(sleeps) == 10  # short first, then the poll interval


def test_state_machine_survives_a_timeout_result():
    state = f.new_state(manifest(max_fix_rounds=0), 30)
    state = f.advance(state, {r.key: f.JobResult(None, None, "", "timed out") for r in state.pending})
    assert state.outcome == "unresolved" and "timed out" in state.unresolved[0]


# ------------------------------------------------------------------ audit fixes


def review_state():
    state = f.new_state(manifest(), 30)
    return run_to(state, [good(), good()])


@pytest.mark.parametrize("line", ["KR_FINDING API: src/a.py: bad", "KR_FINDING api - text", "KR_FINDING: api: text",
                                  "KR_FINDING <task-id>: <file>: <command>: bad", "KR_FINDING a:no space"])
def test_unparsable_finding_lines_never_reach_integrate(line):
    state = review_state()
    assert state.phase == "review"
    done = f.advance(state, {"review:-:0": f.JobResult("r", 0, line + "\nKR_REVIEW_DONE")})
    assert done.outcome == "unresolved" and "unparsed review finding" in done.unresolved[0]
    assert not any(r.kind == "integrate" for r in done.pending)


def test_a_reviewer_that_exits_non_zero_is_not_a_pass():
    state = review_state()
    done = f.advance(state, {"review:-:0": f.JobResult("r", 2, "KR_REVIEW_DONE")})
    assert done.outcome == "review-incomplete"
    assert f.advance(review_state(), {"review:-:0": f.JobResult("r", 0, "all fine")}).outcome == "review-incomplete"


def test_markers_printed_early_in_a_long_log_survive_the_s3_reader():
    prefix = "agents/users/jane/jobs/j1/"
    end = "\n[kr] finished with exit code 0\n"
    noise = "noise line\n" * 40000
    log = "start\nKR_PLAN_BEGIN\nthe plan\nKR_PLAN_END\n" + noise + "KR_FINDING a: src/a.py: bad\n" + noise \
        + "KR_REVIEW_DONE" + end
    result = f.S3Reader(FakeS3Client({prefix + "exit_code": "0", prefix + "output.log": log}), "b", "jane").read("j1")
    assert len(result.log) < f.LOG_KEEP_CHARS + 1000
    assert f.parse_plan(result.log) == "the plan"
    assert f.parse_review(result.log) == (True, [("a", "src/a.py: bad")])


def test_a_timed_out_worker_is_unresolved_and_gets_no_fix_round():
    state = f.new_state(manifest(), 30)
    state = f.advance(state, {"work:a:0": f.JobResult("w1", None, "", "no exit code after 300 minutes"),
                              "work:b:0": f.JobResult("w2", 1, "x")})
    assert state.outcome == "unresolved" and state.fix_rounds == 0 and not state.pending
    assert "may still be running" in state.unresolved[0] and "agent/a" in state.unresolved[0]
    assert len(state.unresolved) == 1


def test_a_worker_that_never_started_still_gets_a_fix_round():
    state = f.new_state(manifest(), 30)
    state = f.advance(state, {"work:a:0": f.JobResult(None, None, "", "not started"), "work:b:0": ok("b")})
    assert state.phase == "test" and not state.outcome


def test_the_fix_prompt_matches_whether_the_branch_continues():
    state = f.new_state(manifest(base="dev"), 30)
    state = f.advance(state, {"work:a:0": f.JobResult("w1", 5, "x"), "work:b:0": f.JobResult("w2", 0, "")})
    state = f.advance(state, {"test:b:0": f.JobResult("t", 1, "FAILED")})
    prompts = {r.task: r.prompt for r in state.pending}
    assert "already has work" not in prompts["a"] and "may not exist" in prompts["a"]
    assert "already has work" in prompts["b"]
    assert [r.base for r in state.pending] == ["dev", "agent/b"]


@pytest.mark.parametrize(("a", "b", "overlap"), [
    ("./", "src/a.py", True), (".", "src/a.py", True), ("src//a.py", "src/a.py", True),
    ("src/./a.py", "src/a.py", True), ("./src/a.py", "src/a.py", True), ("src/a/", "src/a/b.py", True),
    ("src/a", "src/ab/x.py", False), ("/abs", "src/a.py", True), ("src/../x", "y", True)])
def test_files_overlap_normalises_paths(a, b, overlap):
    assert f.files_overlap(a, b) is overlap and f.files_overlap(b, a) is overlap


def test_file_entries_are_stored_normalised_and_dot_dot_is_refused():
    tasks = data()["tasks"]
    tasks[0]["files"] = ["./src//a/./x.py", "docs/"]
    assert f.validate_manifest(data(tasks=tasks)).tasks[0].files == ("src/a/x.py", "docs/")
    tasks[0]["files"] = ["src/./../x"]
    assert "'..'" in errors_of(tasks=tasks)
    tasks[0]["files"] = ["./.github//workflows/x.yml"]
    assert ".github/workflows" in errors_of(tasks=tasks)


def test_task_branch_may_not_clash_with_the_integration_branch_the_base_or_each_other():
    tasks = data()["tasks"]
    tasks[0]["branch"] = "agent/integration-demo"
    assert "integration branch" in errors_of(tasks=tasks)
    tasks = data()["tasks"]
    tasks[0]["branch"] = "agent/a"
    assert "base branch" in errors_of(tasks=tasks, base="agent/a")
    assert "base branch" in errors_of(tasks=tasks, base="Agent/A")
    assert "base branch" in errors_of(tasks=tasks, base="agent/a/b")
    tasks[1]["branch"] = "agent/c.lock/d"
    assert "not a valid branch name" in errors_of(tasks=tasks)
    assert "not a valid branch name" in errors_of(base="main/x.lock/y")
    assert "not a valid branch name" in errors_of(base="main/.hidden")


def test_ownership_helpers():
    assert f.ownership_violations(["src/a/", "docs/x.md", "web/**"], ["src/a/x.py", "docs/x.md", "web/a/b.js",
                                                                      "src/b.py", "docs/y.md"]) == [
        "src/b.py", "docs/y.md"]
    assert f.owns("src/a", "src/a") and f.owns("src/*.py", "src/x.py") and f.owns(".", "any/thing")
    assert not f.owns("/abs", "abs") and not f.owns("src/a", "src/ab/x.py")


def test_test_jobs_list_changed_files_and_a_violation_blocks_integration():
    state = f.new_state(manifest(base="main"), 30)
    state = f.advance(state, results_for(state))
    command = state.pending[0].command
    assert "KR_CHANGED_DONE" in command and "kr_base='main'" in command
    assert command.endswith("( set -o pipefail; make test\n)")
    clean = "KR_CHANGED src/a/x.py\nKR_CHANGED_DONE\n"
    dirty = "KR_CHANGED src/a/x.py\nKR_CHANGED src/b/y.py\nKR_CHANGED_DONE\n"
    state = f.advance(state, {"test:a:0": f.JobResult("t1", 0, dirty), "test:b:0": f.JobResult("t2", 0, "KR_CHANGED src/b/z\nKR_CHANGED_DONE")})
    assert state.phase == "fix" and [r.task for r in state.pending] == ["a"]
    assert "outside the owned list: src/b/y.py" in state.pending[0].prompt
    state = f.advance(state, {state.pending[0].key: ok("w")})
    state = f.advance(state, {"test:a:1": f.JobResult("t3", 0, clean)})
    assert state.phase == "review" and not state.warnings


def test_a_missing_changed_file_list_stops_the_flow_instead_of_skipping_the_check():
    state = f.new_state(manifest(), 30)
    state = f.advance(state, results_for(state))
    state = f.advance(state, {r.key: f.JobResult("t", 0, "") for r in state.pending})
    assert state.outcome == "unresolved" and state.phase == "done"
    assert len(state.unresolved) == 2 and "ownership was not checked" in state.unresolved[0]


def test_a_failing_test_with_no_changed_file_list_still_gets_a_fix_round():
    state = f.new_state(manifest(), 30)
    state = f.advance(state, results_for(state))
    state = f.advance(state, {r.key: f.JobResult("t", 1, "fetch failed") for r in state.pending})
    assert state.phase == "fix" and state.outcome is None


@pytest.mark.skipif(sys.platform == "win32", reason="needs sh")
def test_the_changed_file_command_lists_files_and_keeps_the_test_exit_code(tmp_path):
    import shutil
    import subprocess

    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"], "HOME": str(tmp_path)}

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)

    origin, work = tmp_path / "origin", tmp_path / "work"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "a.txt").write_text("1")
    git("add", ".", cwd=origin)
    git("commit", "-qm", "base", cwd=origin)
    git("checkout", "-qb", "agent/x", cwd=origin)
    (origin / "src").mkdir()
    (origin / "src" / "n.txt").write_text("2")
    git("add", ".", cwd=origin)
    git("commit", "-qm", "work", cwd=origin)
    git("checkout", "-q", "main", cwd=origin)
    git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    for base in ("main", None):
        command = f.exec_test_command("agent/x", "exit 3", str(origin), base, check_files=True)
        done = subprocess.run(["sh", "-c", command], check=False, cwd=work, env=env, capture_output=True, text=True)
        assert done.returncode == 3, done.stderr
        assert f.changed_files(done.stdout) == ["src/n.txt"], (base, done.stdout, done.stderr)


# ------------------------------------------------------------------ S3 reader


class FakeS3Client:
    def __init__(self, objects, error=None):
        self.objects, self.error = objects, error

    def get_object(self, Bucket, Key):
        if self.error:
            raise ClientError({"Error": {"Code": self.error}}, "GetObject")
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": types.SimpleNamespace(read=lambda: self.objects[Key].encode())}


def test_s3_reader_returns_none_until_the_exit_code_exists_then_the_log_tail():
    prefix = "agents/users/jane/jobs/j1/"
    assert f.S3Reader(FakeS3Client({}), "b", "jane").read("j1") is None
    assert f.S3Reader(FakeS3Client({prefix + "exit_code": "  "}), "b", "jane").read("j1") is None
    end = "\n[kr] finished with exit code 3\n"
    objects = {prefix + "exit_code": "3\n", prefix + "output.log": "x" * (f.LOG_KEEP_CHARS + 5) + "END" + end}
    result = f.S3Reader(FakeS3Client(objects), "b", "jane").read("j1")
    assert (result.exit_code, result.job_id, result.log.endswith("END" + end)) == (3, "j1", True)
    assert f.LOG_KEEP_CHARS <= len(result.log) < f.LOG_KEEP_CHARS + 500
    odd = f.S3Reader(FakeS3Client({prefix + "exit_code": "abc"}), "b", "jane").read("j1")
    assert odd.exit_code is None and "unreadable" in odd.error


def test_s3_reader_waits_a_few_polls_for_the_last_log_line_then_gives_up_waiting():
    prefix = "agents/users/jane/jobs/j1/"
    objects = {prefix + "exit_code": "0"}
    reader = f.S3Reader(FakeS3Client(objects), "b", "jane", log_waits=2)
    assert reader.read("j1") is None and reader.read("j1") is None
    assert reader.read("j1").log == ""
    objects[prefix + "output.log"] = "KR_REVIEW_DONE\n[kr] finished with exit code 0\n"
    assert f.S3Reader(FakeS3Client(objects), "b", "jane").read("j1").log.startswith("KR_REVIEW_DONE")


def test_s3_reader_prefers_output_final_log_which_reaches_s3_at_job_end():
    # output.log comes through the mount about a minute late; output-final.log is put at job end.
    prefix = "agents/users/jane/jobs/j1/"
    final = "KR_CHANGED_DONE\n[kr] finished with exit code 0\n"
    objects = {prefix + "exit_code": "0", prefix + "output-final.log": final, prefix + "output.log": "old"}
    assert f.S3Reader(FakeS3Client(objects), "b", "jane").read("j1").log == final


def test_s3_reader_uses_output_log_when_the_final_copy_is_cut_short():
    prefix = "agents/users/jane/jobs/j1/"
    full = "KR_CHANGED_DONE\n" + "x" * 50 + "\n[kr] finished with exit code 0\n"
    objects = {prefix + "exit_code": "0", prefix + "output-final.log": full[-40:], prefix + "output.log": full}

    class Truncated(FakeS3Client):
        def get_object(self, Bucket, Key):
            response = super().get_object(Bucket, Key)
            if Key.endswith("output-final.log"):
                response["Metadata"] = {"log-size": str(len(full))}
            return response

    assert f.S3Reader(Truncated(objects), "b", "jane").read("j1").log.startswith("KR_CHANGED_DONE")


def test_s3_reader_raises_on_access_errors():
    with pytest.raises(KrError, match="Can't read job state"):
        f.S3Reader(FakeS3Client({}, error="AccessDenied"), "b", "jane").read("j1")


# ------------------------------------------------------------------ RuntimeStarter (same helpers as fan and exec)


class FakeRemote:
    session_id = "sess-0123456789"

    def __init__(self, many=None, fail_start=False):
        self.many, self.woken, self.stopped, self.fail_start = many, 0, False, fail_start

    def wake(self):
        self.woken += 1

    def stop(self):
        self.stopped = True
        return True


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    return c.Context()


REPO = types.SimpleNamespace(slug="o/r", to_json=lambda: {"slug": "o/r", "upstream": "u", "fork": "f"})
EXEC_REPO = {"slug": "o/r", "upstream": "u", "remotes": {}}


def test_runtime_starter_uses_start_many_for_agents_and_exec_helpers_for_commands(ctx, monkeypatch):
    monkeypatch.setenv("KR_ENGINE", "kiro")  # a kiro spec has no engine key, exactly as before engines
    calls = {"many": [], "import": [], "exec": []}
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: calls["many"].append(jobs) or
                        [{"job": j, "ok": True} for j, _ in jobs])
    monkeypatch.setattr(c, "_import_changes", lambda *a: calls["import"].append(a[3]))
    monkeypatch.setattr(c, "_start_recorded", lambda ctx_, remote, job_id, mode, slug, summary, spec, engine="kiro":
                        calls["exec"].append((mode, spec)))
    remote = FakeRemote()
    starter = f.RuntimeStarter(ctx, remote, REPO, Path("."), EXEC_REPO)
    out = starter.start([f.JobRequest("w", "work", role="dev", prompt="do it", base="agent/a"),
                         f.JobRequest("t", "test", command="git fetch && npm test")])
    assert out["w"].job_id and out["t"].job_id and remote.woken == 1
    (job_id, spec), = calls["many"][0]
    assert spec == {"mode": "run", "prompt": "do it", "repo": REPO.to_json(), "base": "agent/a", "model": None,
                    "protect_tests": False, "role": "dev"}
    assert [j.id for j in ctx.state.jobs] == [job_id]
    assert calls["import"] == [out["t"].job_id]
    assert calls["exec"][0][0] == "exec" and calls["exec"][0][1]["command"] == "git fetch && npm test"


@pytest.mark.parametrize("env, engine", [(None, "claude"), ("claude", "claude"), ("kiro", "kiro")])
def test_runtime_starter_uses_the_default_engine_like_kr_run(ctx, monkeypatch, env, engine):
    if env:
        monkeypatch.setenv("KR_ENGINE", env)
    else:
        monkeypatch.delenv("KR_ENGINE", raising=False)
    calls = []
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: calls.append(jobs) or
                        [{"job": j, "ok": True} for j, _ in jobs])
    out = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO).start(
        [f.JobRequest("w", "work", prompt="do it")])
    spec = calls[0][0][1]
    assert spec.get("engine") == (engine if engine == "claude" else None)
    assert [(j.id, j.engine) for j in ctx.state.jobs] == [(out["w"].job_id, engine)]

def test_runtime_starter_puts_the_batch_label_in_every_spec_it_starts(ctx, monkeypatch):
    calls = {"many": [], "exec": []}
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: calls["many"].append(jobs) or
                        [{"job": j, "ok": True} for j, _ in jobs])
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)
    monkeypatch.setattr(c, "_start_recorded", lambda ctx_, remote, job_id, mode, slug, summary, spec, engine="kiro":
                        calls["exec"].append(spec))
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO, batch="flow demo")
    starter.start([f.JobRequest("w", "work", prompt="do it"), f.JobRequest("t", "test", command="npm test")])
    assert calls["many"][0][0][1]["batch"] == "flow demo" and calls["exec"][0]["batch"] == "flow demo"
    plain = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO)
    plain.start([f.JobRequest("w", "work", prompt="do it")])
    assert "batch" not in calls["many"][1][0][1]  # no label, no key: the spec stays what it was

def test_runtime_starter_reports_failures_per_job(ctx, monkeypatch):
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: [{"job": jobs[0][0], "ok": True},
                                                                {"job": jobs[1][0], "ok": False, "error": "no disk\nmore"}])

    def bad_import(*a):
        raise KrError("bundle too big\ndetails")

    monkeypatch.setattr(c, "_import_changes", bad_import)
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO)
    out = starter.start([f.JobRequest("a", "work", prompt="1"), f.JobRequest("b", "work", prompt="2"),
                         f.JobRequest("t", "test", command="x")])
    assert out["a"].job_id and out["b"] == f.Started(None, "no disk") and out["t"] == f.Started(None, "bundle too big")


def test_runtime_starter_falls_back_to_one_by_one_on_an_old_image_and_when_start_many_raises(ctx, monkeypatch):
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: None)
    started = []

    def start_recorded(ctx_, remote, job_id, mode, slug, summary, spec, engine="kiro"):
        if summary == "bad":
            raise KrError("start refused")
        started.append(job_id)

    monkeypatch.setattr(c, "_start_recorded", start_recorded)
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO)
    out = starter.start([f.JobRequest("a", "work", prompt="ok"), f.JobRequest("b", "work", prompt="bad")])
    assert out["a"].job_id in started and out["b"] == f.Started(None, "start refused")
    assert ctx.state.jobs == []  # _start_recorded does the recording itself

    def rejected(remote, jobs):
        raise c.StartRejected("runtime says no")

    monkeypatch.setattr(c, "_start_many", rejected)
    out = starter.start([f.JobRequest("a", "work", prompt="ok")])
    assert out["a"] == f.Started(None, "runtime says no")


# ------------------------------------------------------------------ command


@pytest.fixture
def manifest_file(tmp_path):
    path = tmp_path / "flow.yaml"
    path.write_text(MANIFEST_YAML, encoding="utf-8")
    return str(path)


def test_dry_run_prints_the_plan_and_needs_no_config_or_aws(manifest_file, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path / "none"))
    monkeypatch.setattr(c, "Context", lambda *a: pytest.fail("dry run must not open a context"))
    assert main(["flow", manifest_file, "--dry-run", "--repo", "o/r", "--max-jobs", "20"]) == 0
    out = capsys.readouterr().out
    assert "agent/integration-login-fix" in out and "Jobs: 8 without fix rounds" in out and "nothing was started" in out


def test_dry_run_refuses_a_manifest_over_the_default_cap(manifest_file, capsys):
    text = Path(manifest_file).read_text().replace("tasks:", "tasks:\n  - id: c\n    branch: agent/c\n"
                                                   "    files: [c/]\n    prompt: C", 1)
    Path(manifest_file).write_text(text)
    assert main(["flow", manifest_file, "--dry-run"]) == 2
    assert "at least 10 jobs" in capsys.readouterr().err
    assert main(["flow", manifest_file, "--dry-run", "--max-jobs", "10"]) == 0


def test_dry_run_reports_invalid_manifests_with_exit_2(tmp_path, capsys):
    path = tmp_path / "bad.yaml"
    path.write_text("name: x\nbogus: 1\n", encoding="utf-8")
    assert main(["flow", str(path), "--dry-run"]) == 2
    assert "bogus: unknown key" in capsys.readouterr().err


def prepare_command(ctx, monkeypatch, script=None, reused=False, slug="o/r"):
    store = FakeS3Jobs()
    starter = FakeStarter(store, script)
    remote = FakeRemote()
    monkeypatch.setattr(c, "Context", lambda *a: ctx)
    monkeypatch.setattr(c, "resolve_repo", lambda ctx_, repo: types.SimpleNamespace(
        slug="o/r", to_json=dict, fork="https://github.com/jane/r.git", upstream="https://github.com/o/r.git"))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": slug})
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda *a, **k: Path("."))
    monkeypatch.setattr(ctx, "work_session", lambda new=False: remote)
    monkeypatch.setattr(ctx.state, "session_is_fresh", lambda timeout: reused)
    monkeypatch.setattr(f, "RuntimeStarter", lambda *a, **k: starter)
    monkeypatch.setattr(f, "S3Reader", lambda *a: store)
    monkeypatch.setattr(f.time, "sleep", lambda s: None)
    monkeypatch.setattr(f, "existing_branches", lambda manifest, url: [])
    return remote, starter


def test_command_runs_the_flow_prints_the_summary_and_stops_its_own_session(ctx, manifest_file, monkeypatch, capsys):
    remote, starter = prepare_command(ctx, monkeypatch)
    ctx.state.session = remote.session_id
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 0
    captured = capsys.readouterr()
    assert "STEP" in captured.out and "Result: integrated" in captured.out
    assert remote.stopped and "Stopped session" in captured.err and ctx.state.session is None
    assert len(starter.started) == 8
    assert all("'https://github.com/jane/r.git'" in r.command for r in starter.started if r.command and r.kind != "integrate")
    (integrate,) = [r for r in starter.started if r.kind == "integrate"]
    assert "--remote https://github.com/jane/r.git" in integrate.command and integrate.prompt is None

def test_command_leaves_a_session_that_was_already_running(ctx, manifest_file, monkeypatch, capsys):
    remote, _ = prepare_command(ctx, monkeypatch, reused=True)
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 0
    assert not remote.stopped and "left running" in capsys.readouterr().err


def test_command_returns_1_when_the_flow_does_not_integrate(ctx, manifest_file, monkeypatch, capsys):
    remote, _ = prepare_command(ctx, monkeypatch, script={"test": (1, "red")})
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 1
    out = capsys.readouterr().out
    assert "Result: unresolved" in out and "fix rounds used: 2 of 2" in out and remote.stopped


def test_command_stops_the_session_and_prints_progress_when_interrupted(ctx, manifest_file, monkeypatch, capsys):
    remote, starter = prepare_command(ctx, monkeypatch)

    def boom(requests):
        raise KeyboardInterrupt

    starter.start = boom
    with pytest.raises(KeyboardInterrupt):
        f.cmd_flow(None, None, manifest_file, "o/r", 20, False)
    captured = capsys.readouterr()
    assert remote.stopped and "Result: interrupted" in captured.out
    assert "no resume" in captured.err.lower() and "agent/integration-" in captured.err


def test_rerun_advice_names_jobs_that_may_still_run():
    m = manifest()
    assert "may still be running" in f.rerun_advice(m, ["ab12"]) and "ab12" in f.rerun_advice(m, ["ab12"])
    assert "may still be running" not in f.rerun_advice(m, [])


def test_command_reports_a_failing_session_stop(ctx, manifest_file, monkeypatch, capsys):
    remote, _ = prepare_command(ctx, monkeypatch)

    def bad_stop():
        raise RuntimeError("denied")

    remote.stop = bad_stop
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 0
    assert "Couldn't stop the session: denied" in capsys.readouterr().err


def test_command_notes_a_session_that_had_already_ended(ctx, manifest_file, monkeypatch, capsys):
    remote, _ = prepare_command(ctx, monkeypatch)
    remote.stop = lambda: False
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 0
    assert "had already ended" in capsys.readouterr().err


def test_command_refuses_a_repo_that_is_not_the_one_you_are_in_before_starting_anything(ctx, manifest_file,
                                                                                       monkeypatch):
    _, starter = prepare_command(ctx, monkeypatch, slug="other/repo")
    with pytest.raises(KrError, match="clone of the repository"):
        f.cmd_flow(None, None, manifest_file, "o/r", 20, False)
    assert starter.started == []


def test_command_refuses_leftover_branches_before_starting_anything(ctx, manifest_file, monkeypatch):
    _, starter = prepare_command(ctx, monkeypatch)
    monkeypatch.setattr(f, "existing_branches", lambda manifest, url: ["agent/api"])
    with pytest.raises(KrError, match="already exist.*agent/api"):
        f.cmd_flow(None, None, manifest_file, "o/r", 20, False)
    assert starter.started == []


def test_command_leaves_the_session_running_when_a_job_has_no_exit_code(ctx, manifest_file, monkeypatch, capsys):
    remote, _ = prepare_command(ctx, monkeypatch)
    ctx.state.session = remote.session_id

    class Hung(FakeS3Jobs):
        def read(self, job_id):
            return f.JobResult(None, None, "", "no exit code after 300 minutes")

    monkeypatch.setattr(f, "S3Reader", lambda *a: Hung())
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 1
    assert not remote.stopped and "may still be running" in capsys.readouterr().err


def test_clone_slugs_accept_the_clone_and_every_github_remote_such_as_a_fork():
    slugs = f.clone_slugs({"slug": "UBC-CIC/Repo", "remotes": ["https://github.com/Jane/Repo.git", "not a url"]})
    assert slugs == {"ubc-cic/repo", "jane/repo"}
    assert f.clone_slugs({"slug": "o/r"}) == {"o/r"}


def test_command_accepts_the_fork_remote_of_the_clone(ctx, manifest_file, monkeypatch):
    prepare_command(ctx, monkeypatch, slug="upstream/repo")
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": "upstream/repo", "remotes": [
        "https://github.com/upstream/repo.git", "https://github.com/O/R.git"]})
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, False) == 0

def test_command_refuses_a_flow_over_the_cap_before_opening_a_context(manifest_file, monkeypatch):
    text = Path(manifest_file).read_text().replace(
        "tasks:", "tasks:\n  - id: c\n    branch: agent/c\n    files: [c/]\n    prompt: C", 1)
    Path(manifest_file).write_text(text)
    monkeypatch.setattr(c, "Context", lambda *a: pytest.fail("no context for a refused flow"))
    with pytest.raises(KrError, match="--max-jobs"):
        f.cmd_flow(None, None, manifest_file, None, None, False)


def test_default_cap_is_8_and_the_flag_is_in_help(capsys):
    assert f.DEFAULT_MAX_JOBS == 8
    with pytest.raises(SystemExit):
        main(["flow", "--help"])
    out = capsys.readouterr().out
    assert "--dry-run" in out and "--max-jobs" in out


def test_manifest_dict_is_not_mutated_by_validation():
    original = data()
    snapshot = copy.deepcopy(original)
    f.validate_manifest(original)
    assert original == snapshot


def test_wait_for_batch_survives_transient_read_errors_but_not_persistent_ones():
    class Flaky:
        def __init__(self, fails):
            self.fails = fails

        def read(self, job_id):
            if self.fails:
                self.fails -= 1
                raise KrError("throttled")
            return f.JobResult(job_id, 0, "")

    requests = [f.JobRequest("x", "work")]
    started = {"x": f.Started("job-x")}
    done = f.wait_for_batch(requests, started, Flaky(f.MAX_READ_ERRORS - 1), lambda s: None, lambda: 0.0, 1, 10)
    assert done["x"].exit_code == 0
    with pytest.raises(KrError):
        f.wait_for_batch(requests, started, Flaky(f.MAX_READ_ERRORS), lambda s: None, lambda: 0.0, 1, 10)


def test_s3_reader_turns_botocore_errors_into_kr_errors():
    from botocore.exceptions import EndpointConnectionError

    class Broken:
        def get_object(self, Bucket, Key):
            raise EndpointConnectionError(endpoint_url="https://s3")

    with pytest.raises(KrError):
        f.S3Reader(Broken(), "b", "jane").read("j1")


def test_owns_double_star_matches_zero_directories():
    assert f.owns("src/**/*.py", "src/a.py") and f.owns("**/*.py", "a.py")
    assert not f.owns("src/**/*.py", "lib/a.py")


def test_integrate_skipped_task_branch_is_not_integrated():
    state = f.new_state(manifest(), 30)
    state = run_to(state, [good(), good(), good(REVIEW_OK)])
    names = [t.branch for t in state.manifest.tasks]
    skipped = {"status": "ok", "merged": names[1:], "skipped": [{"branch": names[0], "reason": "already in main"}]}
    log = INTEGRATE_OK + "\nKR_MERGE_RESULT " + json.dumps(skipped)
    done = f.advance(state, {"integrate:-:0": f.JobResult("i", 0, log)})
    assert done.outcome == "integrate-failed" and names[0] in done.unresolved[0]
    contained = {"status": "ok", "merged": names[1:], "skipped": [{"branch": names[0], "reason": "already contained in x"}]}
    ok = f.advance(state, {"integrate:-:0": f.JobResult("i", 0, INTEGRATE_OK + "\nKR_MERGE_RESULT " + json.dumps(contained))})
    assert ok.phase == "final-test"


def test_test_command_runs_with_pipefail(tmp_path):
    import subprocess
    command = f.exec_test_command("agent/a", "false | tail -1")
    assert "set -o pipefail" in command
    assert subprocess.run(["bash", "-c", "( set -o pipefail; false | tail -1\n)"], check=False).returncode == 1


def test_manifest_warns_when_a_comment_is_cut_from_a_value():
    warnings = []
    data = f.parse_manifest_text("prompt: Fix issue #12 now\ngoal: 'a # b'\ncommand: ok  # why\nname: x # y\n", warnings)
    assert data["prompt"] == "Fix issue"
    assert len(warnings) == 2 and "'prompt'" in warnings[0] and "'command'" in warnings[1]


def test_runtime_starter_passes_model_and_protect_tests_to_agent_jobs(ctx, monkeypatch):
    monkeypatch.setenv("KR_ENGINE", "kiro")
    calls = []
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: calls.append(jobs) or [{"job": j, "ok": True} for j, _ in jobs])
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO, model="m1", protect_tests=True)
    starter.start([f.JobRequest("w", "work", role="dev", prompt="do it", base="b")])
    (_, spec), = calls[0]
    assert spec["model"] == "m1" and spec["protect_tests"] is True
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO, model="opus")
    starter.start([f.JobRequest("w", "work", role="dev", prompt="do it", base="b", engine="claude")])
    (_, spec), = calls[1]
    assert spec["model"] == c.claude_model("opus") and spec["engine"] == "claude"


def test_the_engine_flag_replaces_the_manifest_engine_but_not_a_task_engine(ctx, manifest_file, monkeypatch, capsys):
    monkeypatch.setenv("KR_ENGINE", "kiro")
    seen = {}
    monkeypatch.setattr(f, "format_plan", lambda m, limit, repo: seen.update(top=m.engine) or "plan")
    assert f.cmd_flow(None, None, manifest_file, "o/r", 20, True, engine="claude", model="sonnet") == 0
    assert seen["top"] == "claude"


def test_flow_flags_reach_cmd_flow(monkeypatch):
    from kiro_remote import cli

    got = {}
    monkeypatch.setattr(f, "cmd_flow", lambda *a, **k: got.update(k) or 0)
    cli.main(["flow", "x.yaml", "--engine", "claude", "--model", "opus", "--protect-tests", "--dry-run"])
    assert got["engine"] == "claude" and got["model"] == "opus" and got["protect_tests"] is True
