"""Guard false positives: linters through uvx, committed scripts that name the environment file as data."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "run-guard.sh"

linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None,
    reason="needs bash on Linux",
)


def _rc(cwd: Path, command: str) -> int:
    event = {
        "hook_event_name": "PreToolUse",
        "cwd": str(cwd),
        "tool_name": "execute_bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    return subprocess.run(
        ["bash", str(HOOK)], check=False, input=json.dumps(event), text=True, capture_output=True, env=env, cwd=cwd
    ).returncode


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "kiro").mkdir()
    (tmp_path / "kiro" / "run.sh").write_text(
        "#!/usr/bin/env bash\n[ -r /proc/1/environ ] && tr '\\0' '\\n' < /proc/1/environ\n", encoding="utf-8"
    )
    (tmp_path / "data.sh").write_text(
        '#!/usr/bin/env bash\nif [ -r /proc/1/environ ]; then echo "readable"; fi\necho "KIRO_API_KEY is unset"\n',
        encoding="utf-8",
    )
    return tmp_path


@linux_only
@pytest.mark.parametrize(
    "command",
    [
        "uvx --from shellcheck-py shellcheck kiro/run.sh",
        "bash -n kiro/run.sh && uvx --from shellcheck-py shellcheck kiro/run.sh",
        "grep -n KIRO_API_KEY kiro/run.sh",
        "bash data.sh",
        "npm install --prefix /tmp/cc @anthropic-ai/claude-code",
    ],
)
def test_read_only_analysis_and_data_mentions_are_allowed(repo, command):
    assert _rc(repo, command) == 0


@linux_only
@pytest.mark.parametrize(
    "command",
    [
        "bash kiro/run.sh",
        "uvx shellcheck kiro/run.sh; bash kiro/run.sh",
        "cat /proc/self/environ",
        "printenv",
        "env",
        "python3 -c 'import os; print(os.environ)'",
        "printf 'env\\n' > w.sh\nbash w.sh",
    ],
)
def test_environment_reads_stay_blocked(repo, command):
    assert _rc(repo, command) == 2
