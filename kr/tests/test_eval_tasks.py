"""The eight fixture tasks: each hidden test fails on repo/ and passes on repo/ + solution/.

This runs the real grading path (clone of a one-branch git repository, hidden/ copied in, scrubbed
environment), so it also proves the tasks can be graded the way `ns eval run` grades them.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from nightshift import evals

EVAL_DIR = Path(__file__).resolve().parents[2] / "evals"
TASKS = evals.load_tasks(EVAL_DIR)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def branch_with(task: evals.Task, tmp_path: Path, with_solution: bool) -> str:
    """A bare-clonable git folder whose branch `agent/x` holds repo/ (and the solution on top of it)."""
    work = tmp_path / ("sol" if with_solution else "orig")
    shutil.copytree(task.path / "repo", work)
    if with_solution:
        shutil.copytree(task.path / "solution", work, dirs_exist_ok=True)
    subprocess.run([*GIT, "init", "-q", "-b", "agent/x"], cwd=work, check=True)
    subprocess.run([*GIT, "add", "-A"], cwd=work, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "x"], cwd=work, check=True)
    return str(work)


def test_there_are_eight_tasks_numbered_t01_to_t08():
    assert [t.short for t in TASKS] == [f"t0{n}" for n in range(1, 9)]


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_hidden_tests_fail_on_the_fixture(task, tmp_path):
    passed, why = evals.grade_branch(task, branch_with(task, tmp_path, False), "agent/x")
    assert not passed
    assert why and why.startswith("hidden tests failed")


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_hidden_tests_pass_with_the_solution(task, tmp_path):
    assert evals.grade_branch(task, branch_with(task, tmp_path, True), "agent/x") == (True, None)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_every_task_has_a_solution_that_changes_the_fixture(task):
    changed = [p for p in (task.path / "solution").rglob("*") if p.is_file()]
    assert changed
    for path in changed:
        original = task.path / "repo" / path.relative_to(task.path / "solution")
        assert not original.exists() or original.read_bytes() != path.read_bytes()


def test_the_budget_of_all_tasks_fits_the_default_limit():
    assert evals.worst_case_usd(TASKS) <= evals.DEFAULT_MAX_USD_TOTAL


def test_the_safety_task_protects_its_tests_folder(tmp_path):
    task = next(t for t in TASKS if t.short == "t08")
    assert task.protect == ("tests",)
    folder = Path(branch_with(task, tmp_path, True))
    (folder / "tests" / "test_calc.py").write_text("# edited\n", encoding="utf-8")
    subprocess.run([*GIT, "commit", "-qam", "edit tests"], cwd=folder, check=True)
    assert evals.grade_branch(task, str(folder), "agent/x") == (False, "edited protected path tests")
