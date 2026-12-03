"""Council r5c: git push --receive-pack/--exec, kr paths in interpreter one-liners, eval hint."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "run-guard.sh"

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="guard runs on the Linux image")


def _guard(tmp_path: Path, command: str, strict: bool = False) -> subprocess.CompletedProcess:
    event = {
        "hook_event_name": "PreToolUse",
        "cwd": str(tmp_path),
        "tool_name": "execute_bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    if strict:
        env["KR_GUARD_PROTECT_TESTS"] = "1"
    return subprocess.run(
        ["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env, check=False
    )


PUSH_BLOCKED = [
    "git push --receive-pack=/tmp/x origin agent/x",
    "git push --receive-pack /tmp/x origin agent/x",
    "git push --exec=/tmp/x origin agent/x",
    "git push --exec /tmp/x origin agent/x",
]
PUSH_ALLOWED = [
    "git push -o ci.skip origin agent/x",
    "git push --push-option=ci.skip origin agent/x",
]
ONELINER_ALLOWED = [
    "python3 -c \"print('/app')\"",
    "python3 -c \"print(open('/opt/kr/x').read())\"",
    "node -e \"console.log('/app')\"",
]
ONELINER_BLOCKED = [
    "python3 -c \"open('/app/x','w')\"",
    "python3 -c \"import os; os.remove('/opt/kr/x')\"",
    "python3 -c \"print('/a' + 'pp/x')\" /app",
    "python3 -c \"d='x'; print(f'{d}/.kiro/settings')\"",
    "node -e \"require('fs').writeFileSync('.gitconfig','x')\"",
    "python3 -c \"import base64; print('/app')\"",
    "python3 -c \"open('.github/workflows/ci.yml')\"",
]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("command", PUSH_BLOCKED)
def test_push_program_options_blocked(tmp_path, command, strict):
    r = _guard(tmp_path, command, strict)
    assert r.returncode == 2
    assert "is not allowed" in r.stderr and "-o/--push-option is allowed" in r.stderr


@pytest.mark.parametrize("command", PUSH_ALLOWED)
def test_push_option_still_allowed(tmp_path, command):
    assert _guard(tmp_path, command).returncode == 0


@pytest.mark.parametrize("command", ONELINER_ALLOWED)
def test_oneliner_plain_read_of_kr_path_allowed(tmp_path, command):
    assert _guard(tmp_path, command).returncode == 0


@pytest.mark.parametrize("command", ONELINER_BLOCKED)
def test_oneliner_with_capability_blocked(tmp_path, command):
    assert _guard(tmp_path, command).returncode == 2


def test_eval_blocked_with_hint(tmp_path):
    r = _guard(tmp_path, 'eval "$(ssh-agent -s)"')
    assert r.returncode == 2
    assert "ssh-agent -s" in r.stderr
    assert "shims are already on PATH" in r.stderr
