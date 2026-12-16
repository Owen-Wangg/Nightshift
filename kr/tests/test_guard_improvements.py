"""Guard improvements: harmless git config keys, scoped proxy variables, linters, closed bypasses."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from guard_pyc import guard_hooks, use_compiled_hook  # noqa: F401  (guard_hooks is the fixture)

HOOK = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks" / "run-guard.sh"

posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("git") is None,
    reason="needs bash and git on a POSIX system",
)


@pytest.fixture(autouse=True)
def _compiled_hook(monkeypatch, request):
    """Run the hook the way the image does: from a copy with a fresh guard.pyc (see guard_pyc.py)."""
    use_compiled_hook(monkeypatch, sys.modules[__name__], request.getfixturevalue("guard_hooks"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "agent/x", str(work)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "i"],
        cwd=work,
        check=True,
    )
    (work / ".github" / "workflows").mkdir(parents=True)
    (work / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (work / "kiro").mkdir()
    (work / "kiro" / "run.sh").write_text(
        "#!/usr/bin/env bash\n[ -r /proc/1/environ ] && tr '\\0' '\\n' < /proc/1/environ\n", encoding="utf-8"
    )
    return work


def _shell(cwd: Path, command: str, strict: bool = False) -> subprocess.CompletedProcess:
    event = {
        "hook_event_name": "PreToolUse",
        "cwd": str(cwd),
        "tool_name": "execute_bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    if strict:
        env["KR_GUARD_PROTECT_TESTS"] = "1"
    return subprocess.run(
        ["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env, check=False
    )


ALLOWED = [
    # item 1: harmless keys
    "git config push.autoSetupRemote true",
    "git config rebase.updateRefs true",
    "git config submodule.recurse true",
    "git config protocol.version 2",
    "git config http.postBuffer 524288000",
    "git config core.compression 9",
    "git config diff.noprefix true",
    "git config gpg.format ssh",
    "git -c protocol.version=2 fetch",
    "git -c http.postBuffer=524288000 fetch",
    "git -c core.pager=cat log",
    "git -c core.pager=false log",
    "git -c pager.log=false log",
    "git -c core.editor=false commit",
    "git config core.pager cat",
    "git config --global core.editor false",
    "git config pager.diff false",
    # item 2: environment
    "GIT_TRACE=0 git status",
    "export GIT_TRACE=0",
    "NO_PROXY=localhost git fetch",
    "NO_PROXY=localhost curl http://localhost:8080",
    "HTTPS_PROXY=http://proxy:3128 npm test",
    "SSL_CERT_FILE=/etc/ssl/ca.pem uv --version",
    "https_proxy=http://proxy:3128 pip list",
    # item 3: integration branches
    "git push origin integration/audit16",
    "git push -u origin HEAD:integration/audit16",
    "git push origin HEAD:refs/heads/integration/audit16",
    # item 4: linters
    "shellcheck kiro/run.sh",
    "shfmt -d kiro/run.sh",
    "bash -n kiro/run.sh",
    "sh -n ./kiro/run.sh",
    "bash -o noexec kiro/run.sh",
    # items 5: harmless neighbours of the closed bypasses
    "git -C .github status",
    "git -C .github log --oneline",
    "git init --quiet",
    "find . -name '*.pyc' -delete",
    "awk '{print > \"out.txt\"}' notes.txt",
    "awk '{print $1}' .github/workflows/ci.yml",
    "echo a.txt | xargs rm",
    "cat notes.txt",
    "aws s3 ls",
]


BLOCKED = [
    # item 1: values that could run a program, and keys outside the list
    "git config core.pager 'sh -c evil'",
    "git config core.editor 'vim -c !sh'",
    "git config pager.log 'less; id'",
    "git config --unset core.pager",
    "git -c core.pager='sh -c evil' log",
    "git -c 'core.editor=vim -c !sh' commit",
    "git -c core.pager log",
    "git config core.hooksPath /tmp/h",
    "git config push.default upstream",
    "git config gpg.program /tmp/x",
    "git config http.proxy http://evil:3128",
    "git config alias.pp push",
    # item 2: variables stay blocked where git or curl can use them
    "GIT_TRACE=1 git status",
    "GIT_TRACE_CURL=1 git fetch",
    "GIT_TRACE=0 GIT_CURL_VERBOSE=1 git fetch",
    "HTTPS_PROXY=http://evil:8080 git fetch",
    "SSL_CERT_FILE=/tmp/ca.pem curl https://github.com",
    "https_proxy=http://evil:8080 bash -c 'git fetch'",
    "export HTTPS_PROXY=http://evil:8080",
    # a dependency fetch runs git for git URLs in the manifest
    "HTTPS_PROXY=http://proxy:3128 npm install",
    "SSL_CERT_FILE=/etc/ssl/ca.pem uv sync",
    "https_proxy=http://proxy:3128 pip install requests",
    "HTTPS_PROXY=http://proxy:3128 cargo build --release",
    "env HTTPS_PROXY=http://evil:8080 git fetch",
    "HTTPS_PROXY=http://evil:8080 npm install && git push origin agent/x ; export SSL_CERT_FILE=/tmp/ca.pem",
    # item 3: protected targets stay blocked
    "git push origin main",
    "git push origin HEAD:main",
    "git push origin integration/audit16 main",
    "git push --force origin integration/audit16",
    # item 4: a linter does not make the process environment readable
    "shellcheck /proc/self/environ",
    "bash -n /proc/self/environ ; cat /proc/self/environ",
    # item 5
    "awk '{print > \".github/workflows/x.yml\"}' notes.txt",
    "awk '{print >> \".github/\" \"workflows/x.yml\"}' notes.txt",
    "awk 'BEGIN{print \"x\" | \"tee .github/workflows/x.yml\"}'",
    "awk 'BEGIN{system(\"rm .github/workflows/ci.yml\")}'",
    "find . -path '*/workflows/*' -delete",
    "find . -name ci.yml -delete",
    "find . -name '*.yml' -exec rm {} +",
    "find .github -name '*.yml' -delete",
    "echo .github/workflows/ci.yml | xargs rm",
    "ls .github/workflows | xargs rm -f",
    "git -C .github add .",
    "git -C .github/workflows commit -m x",
    "git -C .github rm -r workflows",
    "git init --template=/tmp/tpl",
    "git init --template /tmp/tpl newrepo",
    "git clone --template=/tmp/tpl https://github.com/o/r",
    "GIT_TEMPLATE_DIR=/tmp/tpl git init",
    "cat ~/.git-credentials",
    "cat $HOME/.git-credentials",
    "cat ~/.aws/credentials",
    "less /home/agent/.aws/credentials",
    "bash -c 'cat ~/.aws/credentials'",
    "cp ~/.git-credentials /tmp/x",
]


@posix_only
@pytest.mark.parametrize("command", ALLOWED)
def test_allowed(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 0, result.stderr


@posix_only
@pytest.mark.parametrize("command", BLOCKED)
def test_blocked(repo, command):
    result = _shell(repo, command)
    assert result.returncode == 2, result.stderr
    assert "kr-guard BLOCKED" in result.stderr


@posix_only
@pytest.mark.parametrize("command", ALLOWED)
def test_allowed_in_strict_mode(repo, command):
    result = _shell(repo, command, strict=True)
    assert result.returncode == 0, result.stderr


@posix_only
def test_find_name_without_a_matching_workflow_is_allowed(repo):
    assert _shell(repo, "find . -name other.yml -delete").returncode == 0
