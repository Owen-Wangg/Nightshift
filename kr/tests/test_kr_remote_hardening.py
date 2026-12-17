"""Hardening tests for kiro/kr-remote (in-VM job runner)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="kr-remote needs fcntl/posix")

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"


@pytest.fixture()
def rem():
    loader = importlib.machinery.SourceFileLoader("kr_remote_mod", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_timeout_text_includes_seconds(rem):
    assert rem.timeout_text(90) == "1 minute 30 seconds"
    assert rem.timeout_text(3600) == "1 hour"
    assert rem.timeout_text(3661) == "1 hour 1 minute 1 second"
    assert rem.timeout_text(45) == "45 seconds"


def test_validate_spec_rejects_non_string_remotes(rem):
    spec = {"mode": "run", "prompt": "x", "repo": {"slug": "a/b", "remotes": [1]}}
    with pytest.raises(rem.JobError):
        rem.validate_spec(spec)
    spec["repo"]["remotes"] = "https://github.com/a/b"
    with pytest.raises(rem.JobError):
        rem.validate_spec(spec)


@pytest.mark.parametrize("ref", ["refs/heads/main", "--upload-pack=x", "refs/kr/../x", "refs/kr/a b", "refs/kr/a:b",
                                 "refs/kr/x.lock", None])
def test_import_bundle_rejects_bad_ref(rem, monkeypatch, tmp_path, ref):
    monkeypatch.setattr(rem, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(rem, "load_runtime_env", lambda: None)
    spec = {"bundle": {"key": "k", "ref": ref}, "repo": {"slug": "a/b"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(rem.JobError, match="bundle ref"):
        rem.cmd_import_bundle("j20260101-000000-abcdef")


def test_import_bundle_uses_private_temp_dir(rem, monkeypatch, tmp_path):
    monkeypatch.setattr(rem, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(rem, "load_runtime_env", lambda: None)
    monkeypatch.setattr(rem, "exchange_prefix", lambda: "p/")
    monkeypatch.setattr(rem, "ensure_cache", lambda *a, **k: tmp_path)
    seen = []

    class S3:
        def download_file(self, bucket, key, dest):
            seen.append(Path(dest))
            assert oct(Path(dest).parent.stat().st_mode & 0o777) == "0o700"
            raise RuntimeError("stop")

    monkeypatch.setattr(rem, "s3_client", lambda: S3())
    monkeypatch.setenv("KR_BUCKET", "b")
    spec = {"bundle": {"key": "p/k", "ref": "refs/kr/exec"}, "repo": {"slug": "a/b"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(RuntimeError):
        rem.cmd_import_bundle("j20260101-000000-abcdef")
    assert not str(seen[0]).startswith("/tmp/kr-j")
    assert not seen[0].parent.exists()  # cleaned up


def test_remove_job_workspace_skips_worktree_used_by_other_job(rem, monkeypatch, tmp_path):
    jobs, work = tmp_path / "jobs", tmp_path / "work"
    monkeypatch.setattr(rem, "JOBS_DIR", jobs)
    monkeypatch.setattr(rem, "WORK_ROOT", work)
    monkeypatch.setattr(rem, "cache_path", lambda slug: tmp_path)
    (work / "j1").mkdir(parents=True)
    for name in ("j1", "j2"):
        (jobs / name).mkdir(parents=True)
        (jobs / name / "workdir").write_text(str(work / "j1"))
    (jobs / "j1" / "spec.json").write_text(json.dumps({"repo": {"slug": "a/b"}}))
    calls = []
    monkeypatch.setattr(rem, "git", lambda *a, **k: calls.append(a))
    rem.remove_job_workspace(jobs / "j1", "j1")
    assert (work / "j1").is_dir()
    assert not any(a[:2] == ("worktree", "remove") for a in calls)
    (jobs / "j2" / "workdir").write_text("/elsewhere")
    rem.remove_job_workspace(jobs / "j1", "j1")
    assert not (work / "j1").exists()


def test_run_job_process_kills_leftover_group_after_normal_exit(rem, tmp_path):
    pidfile = tmp_path / "pid"
    code = rem.run_job_process(["sh", "-c", f"sleep 60 & echo $! > {pidfile}"], 30)
    assert code == 0
    pid = int(pidfile.read_text())
    deadline = time.time() + 5
    while time.time() < deadline:
        try:  # gone, or a zombie waiting for its new parent to reap it
            state = Path("/", "proc", str(pid), "stat").read_text().rsplit(")", 1)[-1].split()[0]
        except OSError:
            break
        if state in ("Z", "X"):
            break
        time.sleep(0.05)
    else:
        pytest.fail("background process survived")


def test_run_job_process_restores_signal_mask(rem):
    rem.run_job_process(["true"], 10)
    assert signal.SIGTERM not in signal.pthread_sigmask(signal.SIG_BLOCK, [])


def test_unpushed_work_unknown_ancestor_fetches_then_reports(rem, tmp_path, monkeypatch):
    """Remote commit missing locally: merge-base exits 128; the code fetches it and then decides."""
    def run(*a, cwd):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    origin, other, ws = tmp_path / "o.git", tmp_path / "other", tmp_path / "ws"
    run("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    run("clone", "-q", str(origin), str(other), cwd=tmp_path)
    run("commit", "-q", "--allow-empty", "-m", "base", cwd=other)
    run("push", "-q", "origin", "HEAD:refs/heads/main", cwd=other)
    run("clone", "-q", str(origin), str(ws), cwd=tmp_path)
    start = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ws, capture_output=True, text=True, check=False).stdout.strip()
    run("checkout", "-q", "-b", "agent/x", cwd=ws)
    run("commit", "-q", "--allow-empty", "-m", "mine", cwd=ws)
    run("push", "-q", "origin", "agent/x", cwd=ws)
    # someone else advances origin's agent/x: its tip is unknown to the workspace
    run("fetch", "-q", "origin", cwd=other)
    run("checkout", "-q", "-b", "agent/x", "origin/agent/x", cwd=other)
    run("commit", "-q", "--allow-empty", "-m", "later", cwd=other)
    run("push", "-q", "origin", "agent/x", cwd=other)
    # The push left refs/remotes/origin/agent/x at the tip, and unpushed_work trusts that without asking origin
    # (see test_job_path_speed.py). Remove it so this test still covers the ls-remote path.
    run("update-ref", "-d", "refs/remotes/origin/agent/x", cwd=ws)
    logs = []
    calls = []
    real = rem.git_read
    monkeypatch.setattr(rem, "git_read", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert rem.unpushed_work(ws, start, logs.append) == []
    assert any(a[:2] == ("fetch", "--quiet") for a in calls), calls


def test_unpushed_work_other_branch_uses_rev_list_stdin(rem, tmp_path, monkeypatch):
    def run(*a, cwd):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    origin, ws = tmp_path / "o.git", tmp_path / "ws"
    run("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    run("clone", "-q", str(origin), str(ws), cwd=tmp_path)
    run("commit", "-q", "--allow-empty", "-m", "base", cwd=ws)
    run("push", "-q", "origin", "HEAD:refs/heads/main", cwd=ws)
    start = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ws, capture_output=True, text=True,
                           check=False).stdout.strip()
    run("checkout", "-q", "-b", "feature", cwd=ws)
    run("commit", "-q", "--allow-empty", "-m", "f", cwd=ws)
    calls = []
    real = rem.git_read
    monkeypatch.setattr(rem, "git_read", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert rem.unpushed_work(ws, start, lambda m: None) == ["feature"]
    run("push", "-q", "origin", "feature:refs/heads/other", cwd=ws)
    calls.clear()
    assert rem.unpushed_work(ws, start, lambda m: None) == []
    counted = [a for a in calls if a[:2] == ("rev-list", "--count") and "--stdin" in a]
    assert counted and not any(arg.startswith("^") for arg in counted[0])


linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc; kr-remote runs on Linux")


@linux_only
def test_job_child_does_not_inherit_blocked_termination_signals(rem, tmp_path):
    """Regression (build-32): jobs ran with SIGTERM, SIGINT and SIGHUP blocked, so ns cancel, `timeout`
    and Ctrl-C inside a job had no effect until the SIGKILL fallback."""
    out = tmp_path / "status"
    saved = signal.pthread_sigmask(signal.SIG_SETMASK, [])  # a normal parent, whatever ran this test
    try:
        assert rem.run_job_process(["sh", "-c", f"grep SigBlk /proc/self/status > {out}"], 10) == 0
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, saved)
    blocked = int(out.read_text().split()[1], 16)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        assert not blocked & (1 << (sig - 1)), sig


@linux_only
def test_termination_during_spawn_kills_the_new_session(rem):
    import subprocess

    child = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        rem._kill_new_sessions_of_ours()
        assert child.wait(timeout=5) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_spawn_failure_inside_popen_cleans_up_and_reraises(rem, monkeypatch):
    called = []
    monkeypatch.setattr(rem, "_kill_new_sessions_of_ours", lambda: called.append(True))

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(rem.subprocess, "Popen", boom)
    with pytest.raises(KeyboardInterrupt):
        rem.run_job_process(["true"], 10)
    assert called == [True]