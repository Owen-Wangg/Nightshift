"""Regression cases from the audit of kiro/run.sh and kiro/guard/hooks/guard.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
HOOK = KIRO / "guard" / "hooks" / "run-guard.sh"
RUN_SH = KIRO / "run.sh"
TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"

posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("git") is None,
    reason="needs bash and git on a POSIX system",
)


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "agent/x", str(work)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=work,
        check=True,
    )
    (work / ".github").mkdir()
    (work / ".github" / "CODEOWNERS").write_text("* @owner\n")
    return work


def _shell(cwd: Path, command: str) -> subprocess.CompletedProcess:
    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": "execute_bash",
             "tool_input": {"command": command}}
    env = {k: v for k, v in os.environ.items() if k != "NS_GUARD_PROTECT_TESTS"}
    return subprocess.run(["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                          env=env, check=False)


@posix_only
@pytest.mark.parametrize(
    "command",
    [
        "rm -r .gith*",  # a glob reaches the directory that holds the workflows
        "rm -rf .[g]ithub",
        "mv .gith* /tmp/gone",
        "find .github -delete",
        "find ./.github/ -type f -delete",
    ],
)
def test_guard_blocks_removing_the_github_directory_through_a_glob_or_find(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 2, result.stderr
    assert "BLOCKED" in result.stderr


@posix_only
@pytest.mark.parametrize(
    "command",
    [
        "cp .github/CODEOWNERS /tmp/CODEOWNERS.copy",  # a source is only read
        "cp -r .github /tmp/github-copy",
        "find .github -name '*.yml'",
        "rm -rf build dist",
        "rm .gitignore.bak",
    ],
)
def test_guard_allows_ordinary_reads_of_the_github_directory(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 0, result.stderr


@posix_only
@pytest.mark.parametrize(
    "command",
    [
        "cp x .github/workflows/ci.yml",
        "cp a b .github/workflows/",
        "cp -t .github/workflows x",
        "cp --target-directory=.github/workflows x",
    ],
)
def test_guard_still_blocks_copying_into_the_workflows(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 2, result.stderr


@posix_only
def test_guard_env_message_names_the_real_risk(repo):
    result = _shell(repo, "HTTPS_PROXY=http://x git fetch")
    assert result.returncode == 2
    assert "HTTPS_PROXY" in result.stderr
    assert "aliases or hooks" not in result.stderr


@posix_only
def test_github_check_survives_a_response_without_a_status_line(tmp_path):
    """grep finding no HTTP line must not end the script through set -e/pipefail."""
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    helper = fakes / "helper"
    helper.write_text(f"#!/bin/bash\ncat >/dev/null\nprintf 'username=x\\npassword={TOKEN}\\n'\n")
    curl = fakes / "curl"
    curl.write_text("#!/bin/bash\ncat >/dev/null\nexit 0\n")
    helper.chmod(0o755)
    curl.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    script = (f'source "{RUN_SH}"\nNS_GITHUB_HELPER="{helper}"\nNS_GITHUB_RETRY_DELAY=0\n'
              "check_github_token\necho reached-end\n")
    env = {"PATH": f"{fakes}{os.pathsep}{os.environ['PATH']}", "HOME": str(home), "NS_RUN_SH_LIB": "1"}
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, cwd=tmp_path, check=False)
    assert result.returncode == 0, result.stderr
    assert "reached-end" in result.stdout
    assert "HTTP ?" in result.stdout


@posix_only
def test_github_check_overlaps_the_key_fetch_and_a_401_still_stops_the_job():
    """The check starts before the key fetch; its output and exit 4 are replayed afterwards."""
    text = RUN_SH.read_text()
    start = text.index("check_github_token >\"$GH_OUT\"")
    fetch = text.index('KIRO_API_KEY="$(fetch_api_key)"')
    wait = text.index('wait "$GH_PID"')
    assert start < fetch < wait
    assert '[ "$gh_rc" -eq 0 ] || exit "$gh_rc"' in text
