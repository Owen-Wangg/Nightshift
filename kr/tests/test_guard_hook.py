"""Regression cases for kiro/guard/hooks/guard.py, run through the real fail-closed wrapper."""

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

posix_only = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None or shutil.which("git") is None,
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
    return work


def _run(cwd: Path, tool: str, tool_input: dict) -> subprocess.CompletedProcess:
    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": tool, "tool_input": tool_input}
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    return subprocess.run(
        ["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env, check=False
    )


def _shell(cwd: Path, command: str) -> subprocess.CompletedProcess:
    return _run(cwd, "execute_bash", {"command": command})


BLOCKED = [
    # a script whose text is assembled at run time, written and run in one command
    'echo "git pu""sh origin HEAD:main" > /tmp/kr-g-x.sh && bash /tmp/kr-g-x.sh',
    'printf "git pu%s" sh > ./kr-g-y.sh; chmod +x kr-g-y.sh; ./kr-g-y.sh',
    # wrappers that are not in the unwrap list
    "fakeroot git push origin HEAD:main",
    "strace -f git push origin HEAD:main",
    "runuser -u agent -- git push origin HEAD:main",
    "script -qc 'git push origin HEAD:main' /dev/null",
    "parallel 'git push origin HEAD:main' ::: a",
    "chroot / sh -c 'git push origin HEAD:main'",
    # git config --comment hides the real key behind an allowed one
    "git config --comment user.name core.hooksPath /tmp/h",
    # shell patterns in a refspec can expand to the protected name
    "git push origin 'HEAD:ma[i]n'",
    "git push origin 'HEAD:m?in'",
    # git reads its configuration from somewhere else
    "export HOME=/tmp/h; git push origin agent/x",
    "HOME=/tmp/h; git push origin agent/x",
    "export XDG_CONFIG_HOME=/tmp/h && git push origin agent/x",
    "git --git-dir=/tmp/e.git push origin agent/x",
    "git --work-tree=/tmp/w config user.name x",
    # the API key lives in the process environment
    "cat /proc/self/environ",
    "tr '\\0' '\\n' < /proc/1/environ",
    "printenv",
    "env",
    "echo $KIRO_API_KEY",
    "export -p",
]


@posix_only
@pytest.mark.parametrize("command", BLOCKED)
def test_hook_blocks(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 2, result.stderr
    assert "kr-guard BLOCKED" in result.stderr


ALLOWED = [
    "git push origin agent/x",
    "git push -u origin HEAD",
    "git config user.name x",
    "git config --comment why user.name x",
    "echo hello > out.txt && cat out.txt",
    'echo "git push is how you publish" > notes.txt',
    "grep -rn KIRO_API_KEY .",
    "printenv PATH",
    "env FOO=1 true",
    "export FOO=1; ls",
    "fakeroot ls",
    "strace -c ls",
    "git status --short",
    'files=(a b); set -- ${files[@]+"${files[@]}"}; ls',
    'echo "${HOME:-/tmp}" && echo ${x:-"y"}',
]


@posix_only
@pytest.mark.parametrize("command", ALLOWED)
def test_hook_allows_ordinary_commands(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 0, result.stderr


@posix_only
def test_hook_blocks_a_script_with_a_variable_push_branch(repo):
    script = repo / "go.sh"
    script.write_text("b=main\ngit push origin HEAD:$b\n", encoding="utf-8")
    result = _shell(repo, "bash go.sh")
    assert result.returncode == 2, result.stderr


@posix_only
def test_hook_allows_a_script_that_pushes_a_named_branch(repo):
    script = repo / "go.sh"
    script.write_text("git push origin agent/x\n", encoding="utf-8")
    assert _shell(repo, "bash go.sh").returncode == 0


@posix_only
def test_hook_parses_nested_quotes_inside_a_parameter_expansion(repo):
    script = repo / "args.sh"
    script.write_text('set -- ${a[@]+"${a[@]}"}\n# push\n', encoding="utf-8")
    assert _shell(repo, "bash -n args.sh").returncode == 0


@posix_only
def test_hook_unwraps_tool_call_and_the_code_tool(repo):
    wf = repo / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    blocked = _run(
        repo, "tool_call", {"tool_id": "tool::fs_write", "arguments": {"path": ".github/workflows/ci.yml", "text": "x"}}
    )
    assert blocked.returncode == 2, blocked.stderr
    shell = _run(
        repo,
        "tool_call",
        {"tool_id": "tool::execute_bash", "arguments": {"command": "git push origin HEAD:main"}},
    )
    assert shell.returncode == 2, shell.stderr
    ok = _run(repo, "tool_call", {"tool_id": "tool::fs_write", "arguments": {"path": "src/a.py", "text": "x"}})
    assert ok.returncode == 0, ok.stderr
    assert _run(repo, "tool_call", {"tool_id": "tool::fs_write"}).returncode == 2
    fmt = _run(repo, "code", {"operation": "format_code", "file_path": ".github/workflows/ci.yml"})
    assert fmt.returncode == 2, fmt.stderr
    assert _run(repo, "code", {"operation": "search_symbols", "symbol_name": "x"}).returncode == 0
