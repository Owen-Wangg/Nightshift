"""tools/check.sh: valid bash and lists every project check step."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check.sh"

pytestmark = pytest.mark.skipif(
    not SCRIPT.exists() or shutil.which("bash") is None, reason="needs repo checkout and bash"
)

EXPECTED = [
    "pytest -q",
    "--python 3.10",
    "ruff check .",
    "--config ../kiro/ruff.toml ../kiro/kr-remote ../kiro/healthcheck.py ../kiro/guard/hooks/guard.py",
    "--project ci cfn-lint kr/src/kiro_remote/templates/*.yaml",
    "--project ci bandit -q -r kr/src kiro kiro/kr-remote -ll",
    "bash kiro/guard/test-guard.sh",
    (
        "shellcheck kiro/run.sh kiro/git-credential-tokenvault "
        "kiro/guard/hooks/run-guard.sh kiro/guard/test-guard.sh"
    ),
]


@pytest.mark.skipif(os.name == "nt", reason="bash on Windows may be WSL, which can't read a Windows path")
def test_valid_bash():
    r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("fragment", EXPECTED)
def test_lists_step(fragment):
    assert fragment in SCRIPT.read_text(encoding="utf-8")


def test_separate_py310_venv_and_bucket_unset():
    text = SCRIPT.read_text(encoding="utf-8")
    assert ".venv-py310" in text
    assert text.count("env -u KR_BUCKET") == 2


def test_gitignore_has_py310_venv():
    gi = (SCRIPT.parents[1] / ".gitignore").read_text()
    assert ".venv-py310/" in gi


def test_skip_logic_and_all_overrides():
    text = SCRIPT.read_text(encoding="utf-8")
    for needle in ("--all", "KR_CHECK_ALL", "CI:-", "upstream/main", "origin/main", "merge-base", "skipped %s"):
        assert needle in text
    for step in ("test-guard", "shellcheck", "cfn-lint", "bandit", "pytest-py310"):
        assert f"skip_step {step} " in text


def test_lint_runs_before_pytest_and_docs_only_skips_default():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "for phase in lint slow" in text
    assert "pytest-*|test-guard" in text
    assert 'skip_step pytest-default "docs-only change' in text
    assert "DOCS_ONLY" in text
