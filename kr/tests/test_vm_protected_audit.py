"""kr-remote: the end-of-job protected-path audit in result.json (detect only), and its `kr logs` line."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from nightshift import commands as c

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "kiro" / "kr-remote"
GUARD = ROOT / "kiro" / "guard" / "hooks" / "guard.py"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote imports fcntl")
pytestmark = linux_only   # the fixtures load kiro/kr-remote, which imports fcntl


def _load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def rem():
    return _load(SCRIPT, "kr_remote_protected")


def git(cwd, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit_all(repo, message="work"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "work"
    (work / ".github" / "workflows").mkdir(parents=True)
    (work / "tests").mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")
    (work / "tests" / "test_a.py").write_text("def test_a(): pass\n")
    (work / "src.py").write_text("x = 1\n")
    commit_all(work, "start")
    return work


def audit(rem, repo, start, protect_tests=False, skipped=()):
    return rem.protected_changes(repo, start, protect_tests, skipped)


def rows(result):
    return {p["path"]: (p["kind"], p["how"], p["status"]) for p in result["paths"]}


# --- the bypass routes: each one changes a protected file in a way the audit must still see -------------------


@linux_only
def test_nothing_protected_changed_is_checked_and_empty(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / "src.py").write_text("x = 2\n")
    commit_all(repo)
    assert audit(rem, repo, start) == {"checked": True, "paths": [], "total": 0, "truncated": False}


@linux_only
def test_committed_workflow_edit(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / ".github" / "workflows" / "ci.yml").write_text("name: changed\n")
    commit_all(repo)
    assert rows(audit(rem, repo, start)) == {".github/workflows/ci.yml": ("workflow", "committed", "M")}


@linux_only
def test_uncommitted_and_staged_changes(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / ".github" / "workflows" / "ci.yml").write_text("name: unstaged\n")
    (repo / "CLAUDE.md").write_text("be nice\n")
    git(repo, "add", "CLAUDE.md")  # staged only
    got = rows(audit(rem, repo, start))
    assert got[".github/workflows/ci.yml"] == ("workflow", "uncommitted", "M")
    assert got["CLAUDE.md"][0] == "agent-config"


@linux_only
def test_untracked_agent_file_in_any_case_and_nested(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / "sub").mkdir()
    (repo / "sub" / "agents.md").write_text("x\n")
    (repo / ".mcp.json").write_text("{}\n")
    got = rows(audit(rem, repo, start))
    assert got["sub/agents.md"] == ("agent-config", "untracked", "A")
    assert got[".mcp.json"] == ("agent-config", "untracked", "A")


@linux_only
def test_rename_out_of_workflows_lists_both_paths(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", ".github/workflows/ci.yml", "moved.yml")
    commit_all(repo)
    got = rows(audit(rem, repo, start))
    assert got[".github/workflows/ci.yml"] == ("workflow", "committed", "D")  # the deletion is seen
    assert "moved.yml" not in got  # the new name is not protected


@linux_only
def test_rename_into_workflows_is_seen(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "src.py", ".github/workflows/src.py")
    commit_all(repo)
    assert rows(audit(rem, repo, start))[".github/workflows/src.py"] == ("workflow", "committed", "A")


@linux_only
def test_deleted_workflow_in_the_work_tree(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / ".github" / "workflows" / "ci.yml").unlink()
    assert rows(audit(rem, repo, start)) == {".github/workflows/ci.yml": ("workflow", "uncommitted", "D")}


@linux_only
def test_symlink_named_like_an_agent_file(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    os.symlink("src.py", repo / "CLAUDE.md")
    commit_all(repo)
    assert rows(audit(rem, repo, start)) == {"CLAUDE.md": ("agent-config", "committed", "A")}


@linux_only
def test_tests_are_listed_only_with_protect_tests(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / "tests" / "test_a.py").write_text("def test_a(): assert True\n")
    (repo / "pkg_test.go").write_text("package x\n")
    commit_all(repo)
    assert audit(rem, repo, start)["total"] == 0
    got = rows(audit(rem, repo, start, protect_tests=True))
    assert got == {"tests/test_a.py": ("test", "committed", "M"), "pkg_test.go": ("test", "committed", "A")}


@linux_only
def test_change_on_a_side_branch_is_seen_even_if_head_is_clean(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "agent/side")
    (repo / "AGENTS.md").write_text("x\n")
    commit_all(repo)
    git(repo, "checkout", "-q", "main")
    assert rows(audit(rem, repo, start)) == {"AGENTS.md": ("agent-config", "other branch", "A")}


@linux_only
def test_skipped_file_is_listed_as_not_saved(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    got = audit(
        rem,
        repo,
        start,
        skipped=[
            {"path": "CLAUDE.local.md", "reason": "looks like a secret"},
            {"path": "notes.txt", "reason": "over 5 MB"},
            "junk",
        ],
    )
    assert rows(got) == {"CLAUDE.local.md": ("agent-config", "not saved: looks like a secret", "A")}


@linux_only
def test_git_failure_is_reported_as_unchecked_not_as_none_changed(rem, repo):
    got = audit(rem, repo, "0" * 40)
    assert got["checked"] is False and got["total"] == 0
    assert audit(rem, repo.parent / "missing", "0" * 40)["checked"] is False


@linux_only
def test_more_than_the_limit_is_truncated_but_counted(rem, repo):
    start = git(repo, "rev-parse", "HEAD")
    (repo / "docs").mkdir()
    for n in range(150):
        (repo / "docs" / f"{n}").mkdir()
        (repo / "docs" / f"{n}" / "AGENTS.md").write_text("x\n")
    got = audit(rem, repo, start)
    assert got["total"] == 150 and len(got["paths"]) == rem.PROTECTED_LIMIT and got["truncated"] is True


# --- result.json and the log ---------------------------------------------------------------------------------


@linux_only
def test_save_results_adds_the_protected_key_and_logs_warnings(rem, repo, tmp_path):
    start = git(repo, "rev-parse", "HEAD")
    (repo / ".github" / "workflows" / "ci.yml").write_text("name: changed\n")
    commit_all(repo)
    folder = tmp_path / "job"
    folder.mkdir()
    lines = []
    rem._save_results(
        folder, "j20261207-120000-abcdef", {"mode": "run"}, repo, start, [], 0, time.time(), lines.append, None, None
    )
    record = json.loads((folder / "result.json").read_text())
    assert record["protected"]["total"] == 1 and record["protected"]["checked"] is True
    assert record["protected"]["paths"][0] == {
        "path": ".github/workflows/ci.yml",
        "kind": "workflow",
        "how": "committed",
        "status": "M",
    }
    assert "warning: protected path changed: .github/workflows/ci.yml (workflow, committed)" in lines
    assert "exit_code" in record and "status" in record  # the older keys are all still there


@linux_only
def test_exec_jobs_get_no_protected_key(rem, repo, tmp_path):
    folder = tmp_path / "job"
    folder.mkdir()
    rem._save_results(
        folder, "j20261207-120000-abcdef", {"mode": "exec"}, repo, "", [], 0, time.time(), lambda *_: None, None, None
    )
    assert "protected" not in json.loads((folder / "result.json").read_text())


# --- drift: the copies in kr-remote must equal guard.py ------------------------------------------------------


def test_constants_match_guard_py(rem):
    guard = _load(GUARD, "guard_for_protected_drift")
    assert set(rem.PROTECTED_AGENT_FILES) == guard.CLAUDE_CONFIG_FILES
    assert list(rem.PROTECTED_TEST_GLOBS) == guard.TEST_FILE_GLOBS
    assert set(rem.PROTECTED_TEST_DIRS) == guard.TEST_DIRS


@pytest.mark.parametrize(
    "path",
    [
        "tests/a.py",
        "x/__mocks__/m.js",
        "test_x.py",
        "A.spec.ts",
        "conftest.py",
        "FooTest.java",
        "src/main.py",
        "a/.github/workflows/x.yml",
        ".github/ISSUE.md",
    ],
)
def test_kind_agrees_with_the_guards_own_predicates(rem, path):
    guard = _load(GUARD, "guard_for_protected_kind")
    kind = rem.protected_kind(path, True)
    assert (kind == "test") == (guard.is_test_path(path) and not guard.is_workflow_path(path))
    assert (kind == "workflow") == guard.is_workflow_path(path)


# --- the line `kr logs` prints ----------------------------------------------------------------------------


class _S3:
    def __init__(self, result):
        self.result = result


def test_read_job_result_carries_the_count_only_when_above_zero(monkeypatch):
    monkeypatch.setattr(c, "_s3_first", lambda s3, b, p, names: json.dumps(s3.result))
    got = c.read_job_result(_S3({"exit_code": 0, "protected": {"checked": True, "total": 3, "paths": []}}), "b", "p/")
    assert got["protected"] == 3
    for protected in ({"total": 0}, {"total": "x"}, {"total": True}, "junk", None):
        got = c.read_job_result(_S3({"exit_code": 0, "protected": protected}), "b", "p/")
        assert "protected" not in got
    assert "protected" not in c.read_job_result(_S3({"exit_code": 0}), "b", "p/")


def test_protected_line_says_detect_only_and_never_blocks():
    line = c.protected_line(2)
    assert "2" in line and "not blocked" in line and "result.json" in line
