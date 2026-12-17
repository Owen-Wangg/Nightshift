"""False positives found by running a realistic developer session under the guard (round 5)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "run-guard.sh"

posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("git") is None,
    reason="needs bash and git on Linux",
)


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "agent/x", str(work)], check=True)
    return work


def _run(cwd: Path, command: str) -> subprocess.CompletedProcess:
    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": "execute_bash",
             "tool_input": {"command": command}}
    env = {k: v for k, v in os.environ.items() if k != "NS_GUARD_PROTECT_TESTS"}
    return subprocess.run(["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                          env=env, check=False)


@posix_only
@pytest.mark.parametrize(
    "command",
    [
        "x=$(\n  echo hi\n)",
        "x=$(cat <<EOF\nhi\nEOF\n)",
        'msg="$(echo a\necho b)"; echo "$msg"',
        "echo eyJhIjoxfQ== | base64 -d | python3 -m json.tool",
        "base64 -d f.b64 > f.bin; curl -s https://example.com | python3 -m json.tool",
        "base64 -d f.b64 > f.bin || python3 -m json.tool f.json",
        "git -c core.editor=true rebase --continue",
        "git config core.excludesfile /tmp/ignore",
        "git config merge.autostash true",
    ],
)
def test_ordinary_developer_commands_are_allowed(repo, command):
    result = _run(repo, command)
    assert result.returncode == 0, result.stderr


@posix_only
@pytest.mark.parametrize(
    "command",
    [
        "echo cHJpbnQoMSk= | base64 -d | python3",
        "echo cHJpbnQoMSk= | base64 -d | python3 -",
        "echo x | base64 -d | python3 -c 'import sys; exec(sys.stdin.read())'",
        "echo x | base64 -d | python3 -m json.tool | python3",
        "echo x | base64 -d | python3 -m code",
        "echo ZWNobyBoaQ== | base64 -d | sh",
        "git -c 'core.editor=vim -c !sh' rebase --continue",
        "git -c 'core.editor=sh -c evil' rebase --continue",
        "git config core.sshCommand 'ssh -v'",
        "git config core.hooksPath /tmp/hooks",
        "x=$(\n  echo hi\n)\ngit push origin HEAD:main",
        "x=$(echo a\necho b); git push --force origin agent/x",
    ],
)
def test_bypass_forms_stay_blocked(repo, command):
    result = _run(repo, command)
    assert result.returncode == 2, result.stderr
    assert "BLOCKED" in result.stderr
