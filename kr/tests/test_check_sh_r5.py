"""tools/check.sh behaviour: docs-only skip, lint first, the 3.10 import step and the core split.

The script runs inside a scratch git repository with a fake `uv`, so no real check starts.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check.sh"

pytestmark = [
    pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell and a fake uv on PATH"),
    pytest.mark.skipif(not SCRIPT.exists() or shutil.which("bash") is None, reason="needs repo checkout and bash"),
]

FAKE_UV = """#!/usr/bin/env bash
echo "$*" >>"$FAKE_LOG"
case "$*" in *"$FAKE_FAIL"*) [ -n "$FAKE_FAIL" ] && { echo "boom: $*"; exit 1; } ;; esac
exit 0
"""


def git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


@pytest.fixture()
def repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is needed")
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "kr" / "src" / "kiro_remote").mkdir(parents=True)
    (root / "docs" / "changes").mkdir(parents=True)
    (root / "kiro" / "steering").mkdir(parents=True)
    (root / "kiro" / "guard").mkdir(parents=True)
    (root / "kiro" / "guard" / "test-guard.sh").write_text(
        'echo "guard-jobs ${KR_GUARD_TEST_JOBS}" >>"$FAKE_LOG"\n', encoding="utf-8", newline="\n")
    shutil.copy(SCRIPT, root / "tools" / "check.sh")
    (root / "kr" / "src" / "kiro_remote" / "m.py").write_text("X = 1\n", encoding="utf-8", newline="\n")
    (root / "kiro" / "steering" / "agent.md").write_text("a\n", encoding="utf-8", newline="\n")
    (root / "docs" / "changes" / "x.md").write_text("### x\n", encoding="utf-8", newline="\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("uv", "uvx"):
        (bin_dir / name).write_text(FAKE_UV, encoding="utf-8", newline="\n")
        (bin_dir / name).chmod(0o755)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return SimpleNamespace(root=root, bin=bin_dir, log=tmp_path / "uv.log", tmp=tmp_path)


def run_check(repo, *args, fail="", cores=None, extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KR_", "CI"))}
    env.update(PATH=f"{repo.bin}{os.pathsep}{env['PATH']}", FAKE_LOG=str(repo.log), FAKE_FAIL=fail,
               TMPDIR=str(repo.tmp), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    env.update(extra or {})
    r = subprocess.run(["bash", str(repo.root / "tools" / "check.sh"), *args], cwd=repo.root, env=env, capture_output=True,
                       text=True, check=False, timeout=60)
    calls = repo.log.read_text(encoding="utf-8").splitlines() if repo.log.exists() else []
    return r, calls


def ran_pytest(calls):
    return any(" pytest " in f" {c} " and "ruff" not in c for c in calls)


def test_docs_changes_only_skips_pytest_default(repo):
    (repo.root / "docs" / "changes" / "x.md").write_text("### y\n", encoding="utf-8", newline="\n")
    r, calls = run_check(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "skipped pytest-default" in r.stdout
    assert not ran_pytest(calls)


@pytest.mark.parametrize("path", ["kiro/steering/agent.md", "README.md", "docs/user-guide.md"])
def test_other_markdown_keeps_pytest_default(repo, path):
    target = repo.root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n", encoding="utf-8", newline="\n")
    r, calls = run_check(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "skipped pytest-default" not in r.stdout
    assert ran_pytest(calls)


def test_src_change_runs_the_py310_import_step(repo):
    (repo.root / "kr" / "src" / "kiro_remote" / "m.py").write_text("import tomllib\n", encoding="utf-8", newline="\n")
    r, calls = run_check(repo)
    assert "py310-import" in r.stdout and "pass" in r.stdout
    assert any("--python 3.10 python -c" in c and "walk_packages" in c for c in calls)
    r, calls = run_check(repo, fail="walk_packages")
    assert r.returncode == 1 and "py310-import" in r.stdout and "FAIL" in r.stdout


def test_no_py310_import_step_without_src_change(repo):
    (repo.root / "kiro" / "steering" / "agent.md").write_text("b\n", encoding="utf-8", newline="\n")
    _, calls = run_check(repo)
    assert not any("walk_packages" in c for c in calls)


def test_lint_failure_exits_before_any_test_step_starts(repo):
    (repo.root / "kr" / "src" / "kiro_remote" / "m.py").write_text("import os\n", encoding="utf-8", newline="\n")
    r, calls = run_check(repo, fail="ruff check .")
    assert r.returncode == 1, r.stdout
    assert "ruff-kr" in r.stdout and "FAIL" in r.stdout and "test steps not started" in r.stdout
    assert calls and all("ruff" in c for c in calls), calls


def test_all_starts_every_step_even_when_lint_fails(repo):
    r, calls = run_check(repo, "--all", fail="ruff check .")
    assert r.returncode == 1
    assert ran_pytest(calls) and any("cfn-lint" in c for c in calls)


def test_ci_env_runs_every_step(repo):
    r, calls = run_check(repo, extra={"CI": "true"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert ran_pytest(calls)


@pytest.mark.parametrize(("cores", "expected"), [("8", "-n 5"), ("16", "-n 10"), ("2", "-n 1")])
def test_all_splits_cores_five_eighths(repo, cores, expected):
    nproc = repo.bin / "nproc"
    nproc.write_text(f"#!/usr/bin/env bash\necho {cores}\n", encoding="utf-8", newline="\n")
    nproc.chmod(0o755)
    r, calls = run_check(repo, "--all")
    assert r.returncode == 0, r.stdout + r.stderr
    pytest_calls = [c for c in calls if " pytest " in f" {c} "]
    assert len(pytest_calls) == 2 and all(expected in f"{c} " for c in pytest_calls), pytest_calls
    assert f"guard-jobs {expected.split()[1]}" in calls
