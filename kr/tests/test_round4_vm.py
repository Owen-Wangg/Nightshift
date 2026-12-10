"""Round 4 fixes in kiro/run.sh, kiro/git-credential-tokenvault, kiro/healthcheck.py and kiro/kr-remote."""

from __future__ import annotations

import os
import signal
import subprocess
import time

import pytest
from test_durable_results import load_kr_remote  # noqa: F401  (fixture kr_remote)
from test_image_scripts import (  # noqa: F401  (fixture helper and helpers)
    _FETCH_SETUP,
    _fake_python,
    _github,
    _lib,
    _script,
    _worktree,
    helper_copy,
    posix_only,
)
from test_runtime import _exec_prepare_setup, healthcheck  # noqa: F401  (fixture)

SECRET = "REQUEST-VALUE-1234"


@posix_only
def test_fetch_api_key_prints_the_exception_class_and_code_never_its_message(tmp_path):
    wrapper = _fake_python(
        tmp_path,
        "class Boom(Exception):\n    pass\n\n"
        "def client(*a, **k):\n"
        f"    error = Boom('bad value {SECRET}')\n"
        "    error.response = {'Error': {'Code': 'ThrottlingException'}}\n"
        "    raise error\n",
    )
    result = _lib(tmp_path, _FETCH_SETUP, python=str(wrapper))
    assert result.returncode == 1
    assert "Failed to fetch key: Boom (ThrottlingException)" in result.stderr
    assert SECRET not in result.stderr


@posix_only
def test_github_check_does_not_put_an_odd_token_into_the_curl_config(tmp_path):
    marker = tmp_path / "curl-ran"
    result = _github(
        tmp_path,
        "printf 'password=abc\"\\nurl = \"http://evil.example\"\\n'\n",
        f"touch '{marker}'\n",
    )
    assert result.returncode == 0, result.stderr
    assert "unexpected characters" in result.stdout
    assert not marker.exists()


@posix_only
def test_install_guard_sweeps_old_temp_files_but_not_fresh_ones(tmp_path):
    work = _worktree(tmp_path)
    guard = tmp_path / "guard"
    (guard / "hooks").mkdir(parents=True)
    (guard / "agents").mkdir()
    _script(guard / "hooks/run-guard.sh", "exit 0\n")
    (guard / "kr-guard.json").write_text("{}", encoding="utf-8")
    (guard / "agents/reviewer.json").write_text("{}", encoding="utf-8")
    agents = tmp_path / "work-home/.kiro/agents"
    agents.mkdir(parents=True)
    old, fresh = agents / ".install.OLD123", agents / ".install.NEW123"
    for path in (old, fresh):
        path.write_text("x", encoding="utf-8")
    past = time.time() - 3600
    os.utime(old, (past, past))
    result = _lib(work, f'KR_GUARD_DIR="{guard}"\ncd "{work}"\ninstall_guard')
    assert result.returncode == 0, result.stderr
    assert not old.exists()
    assert fresh.exists()


@posix_only
def test_helper_ignores_a_username_that_would_inject_fields(helper):
    env = {"PATH": os.environ["PATH"], "AWS_REGION": "us-west-2", "GITHUB_USERNAME": "dev\npassword=evil\nquit=1"}
    result = subprocess.run(
        ["bash", str(helper), "get"], input="protocol=https\nhost=github.com\npath=owner/repo\n\n",
        capture_output=True, text=True, env=env, check=False,
    )
    assert result.returncode == 0
    assert result.stdout.splitlines()[0] == "username=x-access-token"
    assert result.stdout.count("password=") == 1
    assert "quit=1" not in result.stdout


@posix_only
def test_the_reaper_thread_survives_an_unexpected_oserror(healthcheck, monkeypatch):  # noqa: F811
    class Stop(Exception):
        pass

    sleeps = []

    def fake_sleep(_seconds):
        sleeps.append(1)
        if len(sleeps) >= 3:
            raise Stop

    def fake_waitpid(*_args):
        raise OSError(4, "interrupted")

    monkeypatch.setattr(healthcheck.time, "sleep", fake_sleep)
    monkeypatch.setattr(healthcheck.os, "waitpid", fake_waitpid)
    with pytest.raises(Stop):
        healthcheck._reap_zombies()
    assert len(sleeps) == 3


@posix_only
def test_kill_process_group_does_not_sigkill_a_group_that_is_already_empty(kr_remote, monkeypatch):
    # SIGTERM may be ignored in this process after other tests; the child must not inherit that.
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    finally:
        signal.signal(signal.SIGTERM, previous)
    sent = []
    real = os.killpg

    def spy(pgid, signum):
        sent.append(signum)
        return real(pgid, signum)

    monkeypatch.setattr(kr_remote.os, "killpg", spy)
    kr_remote.kill_process_group(proc)
    assert signal.SIGTERM in sent
    assert signal.SIGKILL not in sent
    assert proc.poll() is not None


@posix_only
def test_kill_process_group_still_kills_a_group_that_ignores_sigterm(kr_remote, monkeypatch):
    monkeypatch.setattr(kr_remote, "KILL_GRACE_SECONDS", 0.3)
    proc = subprocess.Popen(["bash", "-c", "trap '' TERM; echo ready; while :; do sleep 1; done"],
                            start_new_session=True, stdout=subprocess.PIPE)
    assert proc.stdout.readline().strip() == b"ready"  # the trap is installed; no fixed sleep to race against
    proc.stdout.close()
    kr_remote.kill_process_group(proc)
    assert proc.poll() == -signal.SIGKILL


def test_import_bundle_refuses_a_job_id_that_already_has_a_folder(kr_remote, tmp_path, monkeypatch):
    (tmp_path / "jobs" / "job-dup").mkdir()
    called = []
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a: called.append(a))
    with pytest.raises(kr_remote.JobError, match="already exists"):
        kr_remote.cmd_import_bundle("job-dup")
    assert not called


def test_a_leftover_exec_folder_without_git_is_rebuilt(kr_remote, tmp_path, monkeypatch):
    _exec_prepare_setup(kr_remote, tmp_path, monkeypatch)
    shared = tmp_path / "work" / "exec-a__b"
    shared.mkdir(parents=True)
    (shared / "half-made").write_text("x")
    messages = []
    workdir, lock = kr_remote.prepare("job-y", {"mode": "exec", "repo": {"slug": "a/b"}}, messages.append)
    lock.close()
    assert workdir == shared and not (shared / "half-made").exists()
    assert any("rebuilding" in m for m in messages)

