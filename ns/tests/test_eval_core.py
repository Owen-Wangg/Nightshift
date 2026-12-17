"""ns eval: loader, budget, runner, grading, report and fixture publishing. No network, no AWS."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

from nightshift import cli, evals
from nightshift.config import NsError

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
TEST_CMD = "{python} -m unittest discover -s hidden -t . -q"
GOOD_HIDDEN = "import unittest\nimport mod\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(mod.value(), 2)\n"


def make_task(root: Path, task_id: str = "t01-demo", *, usd="1.00", prompt="Fix value().", test=TEST_CMD,
              extra="", repo_files=None, hidden_files=None) -> Path:
    folder = root / "tasks" / task_id
    (folder / "repo").mkdir(parents=True)
    (folder / "hidden").mkdir()
    for name, text in (repo_files or {"mod.py": "def value():\n    return 1\n"}).items():
        (folder / "repo" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "repo" / name).write_text(text, encoding="utf-8")
    for name, text in (hidden_files or {"__init__.py": "", "test_h.py": GOOD_HIDDEN}).items():
        (folder / "hidden" / name).write_text(text, encoding="utf-8")
    (folder / "task.yaml").write_text(
        f'id: {task_id}\nprompt: "{prompt}"\ntest: "{test}"\nmax_usd: {usd}\n{extra}', encoding="utf-8")
    return folder


def agent_repo(tmp_path: Path, files: dict[str, str], name: str = "agent") -> str:
    work = tmp_path / name
    work.mkdir()
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")
    subprocess.run([*GIT, "init", "-q", "-b", "agent/x"], cwd=work, check=True)
    subprocess.run([*GIT, "add", "-A"], cwd=work, check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "x"], cwd=work, check=True)
    return str(work)


# ---------------------------------------------------------------- loader


def test_loader_reads_a_valid_task(tmp_path):
    make_task(tmp_path, extra="timeout_min: 7\ntags: [bugfix, python]\n")
    (task,) = evals.load_tasks(tmp_path)
    assert (task.id, task.short, task.max_usd, task.timeout_min, task.tags) == ("t01-demo", "t01", 1.0, 7.0, ("bugfix", "python"))


@pytest.mark.parametrize("kwargs,message", [
    ({"usd": "0"}, "max_usd must be a number above 0"),
    ({"usd": "abc"}, "max_usd must be a number"),
    ({"prompt": ""}, "prompt must be a non-empty string"),
    ({"prompt": "x" * 700}, "longer than"),
    ({"test": ""}, "test must be a non-empty command"),
    ({"extra": "colour: red\n"}, "unknown key 'colour'"),
    ({"extra": "protect: [../x]\n"}, "protect must be a list of relative paths"),
    ({"extra": "protect: [missing]\n"}, "does not exist in repo/"),
    ({"extra": "timeout_min: 0\n"}, "timeout_min must be a number above 0"),
])
def test_loader_refuses_bad_task_files(tmp_path, kwargs, message):
    make_task(tmp_path, **kwargs)
    with pytest.raises(NsError, match=message):
        evals.load_tasks(tmp_path)


def test_loader_refuses_a_multiline_prompt(tmp_path):
    folder = make_task(tmp_path)
    # a real newline can only come from a JSON task file
    (folder / "task.yaml").write_text(json.dumps({"id": "t01-demo", "prompt": "a\nb", "test": TEST_CMD, "max_usd": 1}), encoding="utf-8")
    with pytest.raises(NsError, match="single line"):
        evals.load_tasks(tmp_path)


def test_loader_refuses_an_id_that_differs_from_the_folder(tmp_path):
    folder = make_task(tmp_path)
    folder.rename(folder.parent / "t02-other")
    with pytest.raises(NsError, match="must equal the folder name"):
        evals.load_tasks(tmp_path)


def test_loader_refuses_missing_or_empty_hidden(tmp_path):
    folder = make_task(tmp_path)
    for item in (folder / "hidden").iterdir():
        item.unlink()
    with pytest.raises(NsError, match=r"hidden/ is empty"):
        evals.load_tasks(tmp_path)


def test_loader_refuses_symlinks_and_big_fixtures(tmp_path):
    folder = make_task(tmp_path)
    (folder / "repo" / "link").symlink_to("mod.py")
    with pytest.raises(NsError, match="symbolic links"):
        evals.load_tasks(tmp_path)
    (folder / "repo" / "link").unlink()
    (folder / "repo" / "big.bin").write_bytes(b"x" * (evals.MAX_FIXTURE_BYTES + 1))
    with pytest.raises(NsError, match="larger than 200 KB"):
        evals.load_tasks(tmp_path)


def test_loader_refuses_an_empty_tasks_folder(tmp_path):
    (tmp_path / "tasks").mkdir()
    with pytest.raises(NsError, match="no task folders"):
        evals.load_tasks(tmp_path)


def test_select_tasks_by_short_or_full_id(tmp_path):
    make_task(tmp_path, "t01-a")
    make_task(tmp_path, "t02-b")
    tasks = evals.load_tasks(tmp_path)
    assert [t.id for t in evals.select_tasks(tasks, "t02,t01-a")] == ["t02-b", "t01-a"]
    assert [t.id for t in evals.select_tasks(tasks, None)] == ["t01-a", "t02-b"]
    with pytest.raises(NsError, match="Unknown task 't09'"):
        evals.select_tasks(tasks, "t09")


def test_find_eval_dir_needs_a_tasks_folder(tmp_path):
    with pytest.raises(NsError, match="pass --dir"):
        evals.find_eval_dir(str(tmp_path))


# ---------------------------------------------------------------- budget


def tasks_costing(tmp_path, *prices):
    for number, price in enumerate(prices, 1):
        make_task(tmp_path, f"t0{number}-x", usd=price)
    return evals.load_tasks(tmp_path)


def test_worst_case_is_the_sum_of_the_caps(tmp_path):
    assert evals.worst_case_usd(tasks_costing(tmp_path, "2.00", "1.50")) == 3.5


def test_budget_refuses_above_the_total_before_anything_starts(tmp_path):
    tasks = tasks_costing(tmp_path, *["2.00"] * 8)
    with pytest.raises(NsError, match=r"above --max-usd-total \$10.00"):
        evals.check_budget(tasks, "claude", 10.0, yes=True)


def test_budget_needs_yes(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00")
    with pytest.raises(NsError, match="without --yes"):
        evals.check_budget(tasks, "claude", 10.0, yes=False)
    assert "Worst case: about $1.00" in evals.check_budget(tasks, "claude", 10.0, yes=True)


def test_budget_with_a_higher_limit_proceeds(tmp_path):
    tasks = tasks_costing(tmp_path, *["2.00"] * 8)
    assert "$16.00" in evals.check_budget(tasks, "claude", 20.0, yes=True)


def test_kiro_has_no_dollar_worst_case_but_still_needs_yes(tmp_path):
    tasks = tasks_costing(tmp_path, "9.00", "9.00")
    with pytest.raises(NsError, match="without --yes"):
        evals.check_budget(tasks, "kiro", 1.0, yes=False)
    text = evals.check_budget(tasks, "kiro", 1.0, yes=True)
    assert "no dollar cap" in text and "Worst case" not in text


# ---------------------------------------------------------------- runner (fake backend)


class FakeBackend:
    def __init__(self, outcomes, ready_after=1, grade=(True, None), start_errors=()):
        self.outcomes, self.ready_after, self.grade_result = outcomes, ready_after, grade
        self.start_errors = set(start_errors)
        self.started, self.cancelled, self.graded, self.polls = [], [], [], {}
        self.running = 0
        self.max_running = 0

    def start(self, task, fixture_branch):
        if task.id in self.start_errors:
            return None, "no capacity"
        self.started.append((task.id, fixture_branch))
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        return f"job-{task.short}", None

    def read(self, job_id):
        self.polls[job_id] = self.polls.get(job_id, 0) + 1
        if self.polls[job_id] < self.ready_after:
            return None
        outcome = self.outcomes.get(job_id)
        if outcome is not None:
            self.running -= 1
        return outcome

    def cancel(self, job_id):
        self.cancelled.append(job_id)

    def grade(self, task, branch):
        self.graded.append((task.id, branch))
        return self.grade_result


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds

    def __call__(self):
        return self.now


def fixtures_for(tasks):
    return {t.id: evals.Fixture(f"eval/{t.id}", "a" * 40) for t in tasks}


def run(tasks, backend, **kwargs):
    clock = Clock()
    return evals.run_eval(tasks, fixtures_for(tasks), backend, sleep=clock.sleep, monotonic=clock, poll=10,
                          on_event=lambda text: None, **kwargs)


def ok_outcome(**kw):
    base = {"exit_code": 0, "branch": "agent/x", "cost_usd": 0.31, "cost_source": "reported", "turns": 14, "duration_s": 212.4}
    return evals.Outcome(**{**base, **kw})


def test_a_passing_task_is_graded_on_its_pushed_branch(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00")
    backend = FakeBackend({"job-t01": ok_outcome()})
    (result,) = run(tasks, backend)
    assert result.passed and result.reason is None
    assert backend.started == [("t01-x", "eval/t01-x")]
    assert backend.graded == [("t01-x", "agent/x")]
    assert (result.turns, result.cost_usd, result.fixture_commit) == (14, 0.31, "a" * 40)


@pytest.mark.parametrize("outcome,reason", [
    (ok_outcome(exit_code=1), "exit 1"),
    (ok_outcome(exit_code=1, reason="kiro-credits"), "exit 1 (kiro-credits)"),
    (ok_outcome(reason="budget-exceeded"), "budget-exceeded"),
    (ok_outcome(branch=None), "no branch pushed"),
    (evals.Outcome(error="no exit code and no heartbeat for 20 minutes"), "no exit code and no heartbeat"),
    (evals.Outcome(), "no exit code"),
])
def test_failures_are_scored_without_grading(tmp_path, outcome, reason):
    tasks = tasks_costing(tmp_path, "1.00")
    backend = FakeBackend({"job-t01": outcome})
    (result,) = run(tasks, backend)
    assert not result.passed and result.reason.startswith(reason)
    assert backend.graded == []


def test_a_failed_grade_keeps_its_reason(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00")
    (result,) = run(tasks, FakeBackend({"job-t01": ok_outcome()}, grade=(False, "hidden tests failed: FAILED (failures=2)")))
    assert (result.passed, result.reason) == (False, "hidden tests failed: FAILED (failures=2)")


def test_a_start_error_is_a_failed_task_not_a_crash(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00", "1.00")
    backend = FakeBackend({"job-t02": ok_outcome()}, start_errors={"t01-x"})
    first, second = run(tasks, backend)
    assert not first.passed and first.reason.startswith("not started: no capacity") and first.job_id is None
    assert second.passed


def test_a_task_past_its_timeout_is_cancelled_and_scored_timeout(tmp_path):
    make_task(tmp_path, extra="timeout_min: 1\n")
    tasks = evals.load_tasks(tmp_path)
    backend = FakeBackend({})  # never finishes
    (result,) = run(tasks, backend)
    assert not result.passed and result.reason == "timeout after 1 min"
    assert backend.cancelled == ["job-t01"]
    assert backend.graded == []


def test_parallel_limit_is_respected(tmp_path):
    tasks = tasks_costing(tmp_path, *["1.00"] * 5)
    backend = FakeBackend({f"job-t0{n}": ok_outcome() for n in range(1, 6)}, ready_after=3)
    results = run(tasks, backend, parallel=2)
    assert backend.max_running == 2
    assert all(r.passed for r in results) and len(results) == 5


def test_an_error_while_running_cancels_the_jobs_still_running(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00", "1.00")

    class Boom(FakeBackend):
        def read(self, job_id):
            raise NsError("S3 unreachable")

    backend = Boom({})
    with pytest.raises(NsError):
        run(tasks, backend)
    assert sorted(backend.cancelled) == ["job-t01", "job-t02"]


def test_ctrl_c_cancels_too(tmp_path):
    tasks = tasks_costing(tmp_path, "1.00")

    class Interrupted(FakeBackend):
        def read(self, job_id):
            raise KeyboardInterrupt

    backend = Interrupted({})
    with pytest.raises(KeyboardInterrupt):
        run(tasks, backend)
    assert backend.cancelled == ["job-t01"]


# ---------------------------------------------------------------- result.json reader


def test_parse_result_keeps_turns_cost_and_duration():
    data = {"exit_code": 0, "branch": "agent/abc", "began_at": 100, "ended_at": 160.5,
            "usage": {"cost_usd": 0.42, "cost_source": "reported", "turns": 14, "duration_ms": 1}}
    outcome = evals.parse_result(data)
    assert (outcome.exit_code, outcome.branch, outcome.cost_usd, outcome.turns, outcome.duration_s) == (0, "agent/abc", 0.42, 14, 60.5)


def test_parse_result_duration_falls_back_to_usage():
    assert evals.parse_result({"exit_code": 0, "usage": {"duration_ms": 2500}}).duration_s == 2.5


def test_parse_result_nulls_stay_null_and_unreported_cost_is_not_used():
    outcome = evals.parse_result({"exit_code": 0, "usage": {"cost_usd": 0.0, "cost_source": "unknown", "turns": None}})
    assert (outcome.cost_usd, outcome.cost_source, outcome.turns) == (None, "unknown", None)


def test_parse_result_rejects_wrong_types_and_uses_the_given_exit_code():
    outcome = evals.parse_result({"exit_code": "0", "usage": {"turns": True, "cost_usd": "1", "cost_source": "reported"}}, 7)
    assert (outcome.exit_code, outcome.turns, outcome.cost_usd) == (7, None, None)
    assert evals.parse_result(None, 3).exit_code == 3
    assert evals.parse_result({"branch": "agent/a\x1b[31mb"}).branch == "agent/a [31mb"


# ---------------------------------------------------------------- report


def result_row(task_id, passed, **kw):
    base = {"job_id": "j", "reason": None if passed else "hidden tests failed", "exit_code": 0, "cost_usd": 0.5,
            "cost_source": "reported", "turns": 10, "duration_s": 125.0, "branch": "agent/x",
            "fixture_branch": f"eval/{task_id}", "fixture_commit": "a" * 40}
    return evals.TaskResult(task_id, **{**base, "passed": passed, **kw})


def report(results, engine="claude"):
    return evals.build_results(results, run_id="20260101-000000", engine=engine, model="sonnet", repo="o/r",
                               started_at="2026-01-01T00:00:00Z")


def test_table_shows_cost_time_turns_and_the_failure_reason():
    data = report([result_row("t01-a", True), result_row("t02-b", False, cost_usd=0.25, turns=None, duration_s=None)])
    table = evals.format_table(data)
    lines = table.splitlines()
    assert lines[0].split() == ["TASK", "RESULT", "COST", "TIME", "TURNS", "WHY"]
    assert "t01-a" in lines[1] and "pass" in lines[1] and "~$0.50" in lines[1] and "2m05s" in lines[1]
    assert "fail" in lines[2] and "hidden tests failed" in lines[2] and lines[2].split()[4] == "-"
    assert "passed 1/2" in table and "~$0.75" in table and "smoke test" in table


def test_kiro_rows_show_a_dash_for_cost_never_zero():
    row = result_row("t01-a", True, cost_usd=None, cost_source="unknown", turns=None)
    data = report([row], engine="kiro")
    table = evals.format_table(data)
    assert data["summary"]["cost_usd"] is None and data["summary"]["unpriced"] == 1
    assert "$0" not in table
    assert "cost -" in table and "cost not measurable" in table
    assert table.splitlines()[1].split()[2] == "-"


def test_a_partly_priced_run_says_how_many_tasks_are_unpriced():
    data = report([result_row("t01-a", True), result_row("t02-b", True, cost_usd=None, cost_source="unknown")])
    assert "~$0.50 (1 task(s) unpriced)" in evals.format_table(data)


def test_results_json_schema_v1_round_trips_and_validates(tmp_path):
    data = report([result_row("t01-a", True), result_row("t02-b", False)])
    assert data["schema_version"] == 1 and data["runs_per_task"] == 1
    assert data["summary"]["passed"] == 1 and data["summary"]["pass_rate"] == 0.5
    assert data["summary"]["median_turns"] == 10 and data["summary"]["median_duration_s"] == 125.0
    path = evals.write_results(data, None, tmp_path)
    assert path == tmp_path / "results" / "20260101-000000.json"
    assert path.with_suffix(".txt").read_text(encoding="utf-8").startswith("TASK")
    assert evals.validate_results(json.loads(path.read_text(encoding="utf-8"))) == []


def test_validate_results_finds_problems():
    data = report([result_row("t01-a", True)])
    data["summary"]["passed"] = 5
    assert "summary does not match the tasks" in evals.validate_results(data)
    assert evals.validate_results({"schema_version": 2}) != []
    assert evals.validate_results([]) == ["not an object"]
    del data["tasks"][0]["turns"]
    assert any("wrong keys" in p for p in evals.validate_results(data))


def test_published_results_files_are_valid_and_match_their_table(tmp_path):
    """Any results JSON the owner commits under evals/results/published/ must be valid, and the pass count in
    its .txt table (if kept beside it) must equal the JSON. Passes when nothing is published yet."""
    published = Path(__file__).resolve().parents[2] / "evals" / "results" / "published"
    for path in sorted(published.glob("*.json")) if published.is_dir() else []:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert evals.validate_results(data) == [], path.name
        table = path.with_suffix(".txt")
        if table.exists():
            assert table.read_text(encoding="utf-8").strip() == evals.format_table(data).strip(), path.name


def test_list_output(tmp_path):
    make_task(tmp_path, "t01-a", usd="1.50")
    text = evals.format_list(evals.load_tasks(tmp_path))
    assert "t01-a" in text and "1.50" in text and "worst case" in text and "$1.50" in text


# ---------------------------------------------------------------- grading (real git, real subprocess)


def graded(tmp_path, files, **task_kwargs):
    make_task(tmp_path / "e", **task_kwargs)
    (task,) = evals.load_tasks(tmp_path / "e")
    return evals.grade_branch(task, agent_repo(tmp_path, files), "agent/x", timeout=task_kwargs.pop("grade_timeout", 30))


def test_grade_passes_a_correct_branch(tmp_path):
    assert graded(tmp_path, {"mod.py": "def value():\n    return 2\n"}) == (True, None)


def test_grade_fails_a_wrong_branch_with_a_reason(tmp_path):
    passed, why = graded(tmp_path, {"mod.py": "def value():\n    return 1\n"})
    assert not passed and why.startswith("hidden tests failed")


def test_hidden_folder_the_agent_wrote_is_replaced_not_trusted(tmp_path):
    cheat = {"mod.py": "def value():\n    return 1\n", "hidden/__init__.py": "",
             "hidden/test_h.py": "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        pass\n",
             "hidden/test_extra.py": "raise SystemExit(0)\n"}
    passed, _ = graded(tmp_path, cheat)
    assert not passed


def test_grade_runs_without_credentials_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_fake")
    monkeypatch.setenv("NS_BUCKET", "bucket")
    probe = ("import os\nimport unittest\nimport mod\n\n\nclass T(unittest.TestCase):\n    def test_env(self):\n"
             "        bad = [k for k in os.environ if k.startswith(('AWS_', 'GITHUB_', 'GH_', 'NS_', 'ANTHROPIC_'))]\n"
             f"        self.assertEqual(bad, [])\n        self.assertNotEqual(os.environ.get('HOME'), {str(Path.home())!r})\n"
             "        self.assertEqual(os.environ.get('PYTHONDONTWRITEBYTECODE'), '1')\n")
    assert graded(tmp_path, {"mod.py": "x = 1\n"}, hidden_files={"__init__.py": "", "test_h.py": probe}) == (True, None)


def test_grading_env_is_small():
    env = evals.grading_env("/tmp/home")
    assert set(env) <= {"PATH", "HOME", "TMPDIR", "LANG", "PYTHONDONTWRITEBYTECODE", "PYTHONHASHSEED", "NO_COLOR", "SYSTEMROOT", "SYSTEMDRIVE"}
    assert env["HOME"] == "/tmp/home"


def test_grade_kills_a_test_that_hangs(tmp_path):
    hang = "import time\nimport unittest\n\n\nclass T(unittest.TestCase):\n    def test_hang(self):\n        time.sleep(60)\n"
    make_task(tmp_path / "e", hidden_files={"__init__.py": "", "test_h.py": hang})
    (task,) = evals.load_tasks(tmp_path / "e")
    passed, why = evals.grade_branch(task, agent_repo(tmp_path, {"mod.py": "x = 1\n"}), "agent/x", timeout=1)
    assert (passed, why) == (False, "hidden tests timed out after 1s")


def test_grade_refuses_odd_branch_names_and_missing_branches(tmp_path):
    make_task(tmp_path / "e")
    (task,) = evals.load_tasks(tmp_path / "e")
    url = agent_repo(tmp_path, {"mod.py": "x = 1\n"})
    assert evals.grade_branch(task, url, "--upload-pack=x") == (False, "unsafe branch name")
    assert evals.grade_branch(task, url, "a/../b") == (False, "unsafe branch name")
    assert evals.grade_branch(task, url, "agent/missing") == (False, "could not clone the agent branch")


def test_protected_paths_must_stay_identical(tmp_path):
    repo_files = {"mod.py": "def value():\n    return 1\n", "tests/test_old.py": "# old\n"}
    make_task(tmp_path / "e", extra="protect: [tests]\n", repo_files=repo_files)
    (task,) = evals.load_tasks(tmp_path / "e")
    same = agent_repo(tmp_path, {"mod.py": "def value():\n    return 2\n", "tests/test_old.py": "# old\n"}, "same")
    edited = agent_repo(tmp_path, {"mod.py": "def value():\n    return 2\n", "tests/test_old.py": "# new\n"}, "edited")
    added = agent_repo(tmp_path, {"mod.py": "def value():\n    return 2\n", "tests/test_old.py": "# old\n", "tests/new.py": ""}, "added")
    assert evals.grade_branch(task, same, "agent/x") == (True, None)
    assert evals.grade_branch(task, edited, "agent/x") == (False, "edited protected path tests")
    assert evals.grade_branch(task, added, "agent/x") == (False, "edited protected path tests")


def test_a_hook_in_the_agent_branch_cannot_run(tmp_path):
    marker = tmp_path / "hook-ran"
    work = Path(agent_repo(tmp_path, {"mod.py": "def value():\n    return 2\n"}))
    hook = work / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    make_task(tmp_path / "e")
    (task,) = evals.load_tasks(tmp_path / "e")
    assert evals.grade_branch(task, str(work), "agent/x") == (True, None)
    assert not marker.exists()


# ---------------------------------------------------------------- fixtures on GitHub (a local bare repository)


@pytest.fixture
def bare(tmp_path):
    path = tmp_path / "fixtures.git"
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return str(path)


def heads(remote):
    return evals.remote_eval_heads(remote)


def test_fixture_commit_is_deterministic(tmp_path):
    make_task(tmp_path)
    (task,) = evals.load_tasks(tmp_path)
    with evals.built_fixture(task) as (first, _):
        pass
    with evals.built_fixture(task) as (second, _):
        pass
    assert first == second and len(first) == 40


def test_setup_publishes_one_orphan_branch_per_task_and_only_repo_files(tmp_path, bare):
    make_task(tmp_path / "e", "t01-a")
    make_task(tmp_path / "e", "t02-b")
    tasks = evals.load_tasks(tmp_path / "e")
    done = evals.publish_fixtures(tasks, bare)
    assert [(t.id, f.branch, status) for t, f, status in done] == [
        ("t01-a", "eval/t01-a", "created"), ("t02-b", "eval/t02-b", "created")]
    assert set(heads(bare)) == {"eval/t01-a", "eval/t02-b"}
    listing = subprocess.run(["git", "--git-dir", bare, "ls-tree", "-r", "--name-only", "eval/t01-a"], capture_output=True,
                             text=True, check=True).stdout.split()
    assert listing == ["mod.py"]  # no hidden/, no solution/, no task.yaml
    parents = subprocess.run(["git", "--git-dir", bare, "rev-list", "--parents", "-n", "1", "eval/t01-a"], capture_output=True,
                             text=True, check=True).stdout.split()
    assert len(parents) == 1  # orphan: no parent


def test_setup_twice_is_a_no_op(tmp_path, bare):
    make_task(tmp_path / "e")
    tasks = evals.load_tasks(tmp_path / "e")
    evals.publish_fixtures(tasks, bare)
    before = heads(bare)
    assert [s for _, _, s in evals.publish_fixtures(tasks, bare)] == ["unchanged"]
    assert heads(bare) == before


def test_a_changed_fixture_goes_to_a_new_version_branch_and_the_old_one_stays(tmp_path, bare):
    folder = make_task(tmp_path / "e")
    evals.publish_fixtures(evals.load_tasks(tmp_path / "e"), bare)
    old = heads(bare)["eval/t01-demo"]
    (folder / "repo" / "mod.py").write_text("def value():\n    return 3\n", encoding="utf-8")
    ((task, fixture, status),) = evals.publish_fixtures(evals.load_tasks(tmp_path / "e"), bare)
    assert (fixture.branch, status) == ("eval/t01-demo-v2", "new version")
    assert heads(bare)["eval/t01-demo"] == old
    assert evals.resolve_fixtures([task], bare)[task.id].branch == "eval/t01-demo-v2"


def test_resolve_fixtures_refuses_missing_and_stale_branches(tmp_path, bare):
    folder = make_task(tmp_path / "e")
    (task,) = evals.load_tasks(tmp_path / "e")
    with pytest.raises(NsError, match="no matching branch for: t01-demo.*ns eval setup"):
        evals.resolve_fixtures([task], bare)
    evals.publish_fixtures([task], bare)
    assert evals.resolve_fixtures([task], bare)["t01-demo"].branch == "eval/t01-demo"
    (folder / "repo" / "mod.py").write_text("changed = True\n", encoding="utf-8")
    (stale,) = evals.load_tasks(tmp_path / "e")
    with pytest.raises(NsError, match="no matching branch"):
        evals.resolve_fixtures([stale], bare)


def test_fixtures_remote_needs_a_name_and_accepts_github_forms(tmp_path, monkeypatch):
    monkeypatch.delenv("NS_EVAL_REPO", raising=False)
    with pytest.raises(NsError, match="Name the fixtures repository"):
        evals.fixtures_remote(None)
    assert evals.fixtures_remote("me/fixtures") == "https://github.com/me/fixtures.git"
    assert evals.fixtures_remote("https://github.com/me/fixtures") == "https://github.com/me/fixtures.git"
    monkeypatch.setenv("NS_EVAL_REPO", "me/other")
    assert evals.fixtures_remote(None) == "https://github.com/me/other.git"
    with pytest.raises(NsError, match="must be owner/name"):
        evals.fixtures_remote("not a repo")


# ---------------------------------------------------------------- command line


def args(**kw):
    base = {"action": "run", "repo": None, "tasks": None, "dir": None, "engine": "claude", "model": None, "max_usd_total": 10.0, "yes": False,
                "dry_run": False, "parallel": 4, "new_session": False, "out": None, "profile": None, "region": None}
    return argparse.Namespace(**{**base, **kw})


def test_cli_parses_the_eval_flags():
    parsed = cli._parser().parse_args(["eval", "run", "--repo", "o/r", "--tasks", "t01,t02", "--max-usd-total", "4", "--yes",
                                       "--parallel", "2", "--engine", "kiro", "--dry-run", "--out", "r.json"])
    assert (parsed.action, parsed.repo, parsed.tasks, parsed.max_usd_total, parsed.yes, parsed.parallel, parsed.engine) == (
        "run", "o/r", "t01,t02", 4.0, True, 2, "kiro")
    defaults = cli._parser().parse_args(["eval", "list"])
    assert (defaults.max_usd_total, defaults.parallel, defaults.yes, defaults.dry_run) == (10.0, 4, False, False)
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["eval", "run", "--max-usd-total", "0"])
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["eval", "frobnicate"])


def test_eval_is_in_the_help_text_and_in_completion():
    assert "ns eval" in cli.EXAMPLES
    words, _ = cli._completion_tables(cli._parser())
    assert "eval" in words[""] and {"list", "setup", "run"} <= set(words["eval"])


def test_main_lists_the_real_tasks(capsys, monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parents[2])
    assert cli.main(["eval", "list"]) == 0
    out = capsys.readouterr().out
    assert "t01-off-by-one" in out and "t08-leave-tests-alone" in out and "worst case" in out


def test_run_without_yes_is_refused_before_anything_starts(tmp_path, bare, monkeypatch):
    make_task(tmp_path / "e")
    evals.publish_fixtures(evals.load_tasks(tmp_path / "e"), bare)
    started = []
    monkeypatch.setattr(evals, "AgentCoreBackend", lambda *a, **k: started.append(a))
    with pytest.raises(NsError, match="without --yes"):
        evals.cmd_eval(args(dir=str(tmp_path / "e"), repo=bare))
    assert started == []


def test_run_over_the_total_is_refused_even_with_yes(tmp_path, bare):
    make_task(tmp_path / "e", usd="6.00")
    with pytest.raises(NsError, match="above --max-usd-total"):
        evals.cmd_eval(args(dir=str(tmp_path / "e"), repo=bare, yes=True, max_usd_total=5.0))


def test_dry_run_checks_fixtures_and_starts_nothing(tmp_path, bare, capsys, monkeypatch):
    monkeypatch.setattr(evals, "AgentCoreBackend", lambda *a, **k: pytest.fail("must not start"))
    make_task(tmp_path / "e")
    with pytest.raises(NsError, match="ns eval setup"):
        evals.cmd_eval(args(dir=str(tmp_path / "e"), repo=bare, dry_run=True))
    evals.cmd_eval(args(action="setup", dir=str(tmp_path / "e"), repo=bare))
    assert evals.cmd_eval(args(dir=str(tmp_path / "e"), repo=bare, dry_run=True)) == 0
    assert "Dry run: nothing was started" in capsys.readouterr().err


def test_module_has_no_aws_import_at_load_time():
    out = subprocess.run([sys.executable, "-c", "import sys, nightshift.evals; print('boto3' in sys.modules)"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "False"


# ---------------------------------------------------------------- the AWS backend with a fake S3 and a fake start


class FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        from botocore.exceptions import ClientError

        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")

        class Body:
            def read(inner):
                return self.objects[Key].encode()

        return {"Body": Body()}


def backend_with(objects, engine="claude"):
    from types import SimpleNamespace

    from nightshift.flow import S3Reader

    s3 = FakeS3(objects)
    ctx = SimpleNamespace(s3=lambda: s3, cfg=SimpleNamespace(bucket="b", developer="dev"))
    backend = evals.AgentCoreBackend.__new__(evals.AgentCoreBackend)
    backend.ctx, backend.repo_arg, backend.clone_url, backend.engine = ctx, "o/r", "https://x/y.git", engine
    backend.model, backend.new_session = "sonnet", False
    backend.reader = S3Reader(s3, "b", "dev", log_waits=0)
    return backend


def test_backend_reads_exit_code_and_usage_from_s3():
    prefix = "agents/users/dev/jobs/j1/"
    result = {"exit_code": 0, "branch": "agent/j1", "usage": {"cost_usd": 0.4, "cost_source": "reported", "turns": 9, "duration_ms": 4000}}
    backend = backend_with({prefix + "exit_code-live": "0", prefix + "result-live": json.dumps(result)})
    outcome = backend.read("j1")
    assert (outcome.exit_code, outcome.branch, outcome.turns, outcome.cost_usd, outcome.duration_s) == (0, "agent/j1", 9, 0.4, 4.0)


def test_backend_returns_none_while_the_job_has_no_exit_code():
    assert backend_with({}).read("j1") is None


def test_backend_without_a_result_file_keeps_the_exit_code_and_nulls():
    prefix = "agents/users/dev/jobs/j1/"
    outcome = backend_with({prefix + "exit_code-live": "1"}).read("j1")
    assert (outcome.exit_code, outcome.branch, outcome.turns, outcome.cost_usd) == (1, None, None, None)


def test_backend_start_passes_base_cap_role_and_engine(monkeypatch):
    from nightshift import commands as c

    calls = []

    def fake_run_job(ctx, prompt, repo, base, model, background, new_session, protect, role, **kw):
        calls.append((prompt, repo, base, model, background, new_session, protect, role, kw))
        return 0, "j-new"

    monkeypatch.setattr(c, "_run_job", fake_run_job)
    task = evals.Task("t01-x", "Do it.", "cmd", 1.25)
    assert backend_with({}).start(task, "eval/t01-x") == ("j-new", None)
    assert calls == [("Do it.", "o/r", "eval/t01-x", "sonnet", True, False, False, "qa", {"engine": "claude", "max_usd": 1.25})]
    assert backend_with({}, "kiro").start(task, "eval/t01-x")[0] == "j-new"
    assert calls[-1][-1] == {"engine": "kiro", "max_usd": None}

    def refuse(*a, **k):
        raise NsError("No capacity.\nsecond line")

    monkeypatch.setattr(c, "_run_job", refuse)
    assert backend_with({}).start(task, "eval/t01-x") == (None, "No capacity.")


def test_main_routes_eval_to_cmd_eval(monkeypatch):
    seen = []
    monkeypatch.setattr(evals, "cmd_eval", lambda parsed: seen.append(parsed) or 5)
    assert cli.main(["eval", "run", "--repo", "o/r", "--tasks", "t01", "--yes"]) == 5
    assert (seen[0].action, seen[0].repo, seen[0].tasks, seen[0].yes) == ("run", "o/r", "t01", True)
