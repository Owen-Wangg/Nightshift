"""Security regressions found reviewing PR #42: guard allowances, kr-remote validators, office ticket, scan."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "kiro" / "guard" / "hooks" / "run-guard.sh"
SCRIPT = ROOT / "kiro" / "kr-remote"

linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("git") is None,
    reason="needs bash and git on Linux",
)


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "agent/x", str(work)], check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "i"],
        cwd=work,
        check=True,
    )
    (work / "push.sh").write_text("git push origin main\n", encoding="utf-8")
    (work / "tests").mkdir()
    (work / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    return work


def _run(cwd: Path, command: str, strict: bool = False) -> int:
    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": "execute_bash",
             "tool_input": {"command": command}}
    env = {k: v for k, v in os.environ.items() if k != "KR_GUARD_PROTECT_TESTS"}
    if strict:
        env["KR_GUARD_PROTECT_TESTS"] = "1"
    done = subprocess.run(["bash", str(HOOK)], input=json.dumps(event), capture_output=True, text=True, env=env,
                          check=False)
    assert "failed closed" not in done.stderr, done.stderr
    return done.returncode


@linux_only
@pytest.mark.parametrize("command", [
    "bash -n +n push.sh",  # +n turns execution back on
    "sh -n +o noexec push.sh",
    "bash -n -o noexec +o noexec push.sh",
    "HTTPS_PROXY=http://127.0.0.1:9 bash -c \"g'it' fetch\"",  # git hidden from the name check
    "HTTPS_PROXY=http://127.0.0.1:9 sh ./push.sh",
    "env HTTPS_PROXY=http://127.0.0.1:9 make",
    "GIT_TRACE=\"0\n\" git status",  # `$` matched before the newline: trace to a file named "0\n"
])
def test_guard_blocks_bypass(repo, command):
    assert _run(repo, command) == 2


@linux_only
@pytest.mark.parametrize("command", [
    "bash -n push.sh",
    "bash -vn push.sh",
    "shellcheck push.sh",
    "HTTPS_PROXY=http://127.0.0.1:9 npm install",
    "GIT_TRACE=0 git status",
    "NO_PROXY=* git fetch",
])
def test_guard_keeps_legit_cases(repo, command):
    assert _run(repo, command) == 0


@linux_only
@pytest.mark.parametrize("flag", ["-w=true", "--write=true", "-w"])
def test_shfmt_write_flag_forms_are_checked(repo, flag):
    assert _run(repo, f"shfmt {flag} tests/test_a.py", strict=True) == 2


# ---------------------------------------------------------------- kr-remote


@pytest.fixture()
def rem():
    loader = importlib.machinery.SourceFileLoader("kr_remote_r5", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_r5", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@linux_only
@pytest.mark.parametrize("name", ["a\n", "ab\n"])
def test_job_id_rejects_trailing_newline(rem, name):
    with pytest.raises(rem.JobError):
        rem.check_job_id(name)


@linux_only
def test_patterns_reject_trailing_newline(rem):
    assert not rem.GITHUB_HTTPS_URL.match("https://github.com/a/b\n")
    assert not rem.BUNDLE_REF_PATTERN.match("refs/kr/x\n")
    assert not rem.SLUG_PATTERN.match("a/b\n")
    assert rem.GITHUB_HTTPS_URL.match("https://github.com/a/b")


# ---------------------------------------------------------------- office ticket and scan


def test_ticket_expires_and_is_single_use():
    from kiro_remote import office

    clock = [0.0]
    server = office.make_server(object(), "bucket", "dev")
    try:
        server.ticket_clock = lambda: clock[0]
        old, fresh = server.new_ticket(), server.new_ticket()
        assert server.use_ticket(fresh) and not server.use_ticket(fresh)
        clock[0] = office.TICKET_TTL_SECONDS + 1
        assert not server.use_ticket(old)
        assert not server.use_ticket("")
        assert not server.use_ticket("\u00e9" * 5)  # non-ASCII input must not raise
    finally:
        server.server_close()


@pytest.mark.parametrize("text", [
    "-----BEGIN PGP PRIVATE KEY BLOCK-----\nabc",
    "token = ghp_" + "a" * 36,
    "github_pat_" + "A1" * 30,
])
def test_content_scan_catches_more_formats(tmp_path, text):
    from kiro_remote import gitlocal

    (tmp_path / "notes.md").write_text(text)
    assert gitlocal._should_skip(tmp_path, "notes.md", 1024 * 1024)
