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


def test_docs_only_skips_default():
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'skip_step pytest-default "docs-only change' in text
    assert "'^docs/(changes|research)/'" in text
    assert "DOCS_ONLY" in text


def test_every_step_starts_together_and_guard_workers_are_set():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "for phase in lint slow" not in text
    assert 'KR_GUARD_TEST_JOBS="$GUARD_JOBS" bash kiro/guard/test-guard.sh' in text
    assert "KR_CHECK_NDEFAULT" in text and "KR_CHECK_N310" in text


def test_test_guard_runs_the_precompiled_pyc():
    guard = (SCRIPT.parents[1] / "kiro" / "guard" / "test-guard.sh").read_text(encoding="utf-8")
    assert "py_compile" in guard
    assert 'HOOK="$T/hooks/run-guard.sh"' in guard
    assert 'HOOK="$GUARD_DIR/hooks/run-guard.sh"' not in guard


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell and nproc")
@pytest.mark.parametrize("cores", ["8", "4"])
def test_all_split_is_5_5_5_on_8_cores(cores, tmp_path):
    """Extract the split block and run it with fake step lists: workers must not oversubscribe the cores."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("HAVE_DEFAULT=0")
    end = text.index("GUARD_JOBS=")
    end = text.index("\n", end)
    snippet = (
        f"CORES={cores}; STEPS=(pytest-default pytest-py310 test-guard); PY310_FILES=()\n"
        + text[start:end]
        + '\necho "$NDEFAULT $N310 $GUARD_JOBS"\n'
    )
    script = tmp_path / "split.sh"
    script.write_text(snippet, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("KR_")}
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, check=False)
    nd, n310, gj = (int(x) for x in r.stdout.split())
    if cores == "8":
        assert (nd, n310, gj) == (5, 5, 5)
    assert max(nd, n310, gj) < int(cores)  # never every core for each run (8 / 8 / 4 gave timing failures)
