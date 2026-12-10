"""Guard tokenizer: bash ANSI-C quoting ($'...') with an escaped single quote, and escapes that spell protected things."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "run-guard.sh"

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="guard runs on the Linux image")


def _guard(tmp_path: Path, command: str) -> subprocess.CompletedProcess:
    event = {
        "hook_event_name": "PreToolUse",
        "cwd": str(tmp_path),
        "tool_name": "execute_bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    return subprocess.run(
        ["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env, check=False
    )


ALLOWED = [
    r"echo $'it\'s fine'",
    r"echo $'a\'b' && git status",
    r"echo $'\''",
    r"echo $'two \'quotes\' here' | wc -c",
    r"x=$(echo $'it\'s'); echo done",
    r"echo $'tab\there\\' ; git status",
    r"echo ${HOME:-$'it\'s'}",
    "cat > notes.sh <<'EOF'\necho $'it\\'s'\nEOF",
]
BLOCKED = [
    r"echo $'\'' ; git push origin main",
    r"git push origin $'ma\x69n'",
    r"echo x > $'.github\x2fworkflows/ci.yml'",
    r"echo x > $'.github/workflows/ci.yml'",
    r"cat $'/proc/self/\x65nviron'",
    r"cat $'\x2fproc\x2fself\x2fenviron'",
    r"cat $'\057proc/self/environ'",
    r"printenv $'KIRO_\x41PI_KEY'",
    r"echo $(printenv $'KIRO_\x41PI_KEY' $'\'')",
    r"echo $'it\'s' ; git push origin $'\155ain'",
]


@pytest.mark.parametrize("cmd", ALLOWED)
def test_ansi_c_allowed(tmp_path, cmd):
    r = _guard(tmp_path, cmd)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("cmd", BLOCKED)
def test_ansi_c_still_blocked(tmp_path, cmd):
    r = _guard(tmp_path, cmd)
    assert r.returncode == 2, (r.returncode, r.stderr)
