"""kr-remote round 3: resume lock, doctor timeout, atomic files, prune order, logs offsets, broken pipe."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
import types

import pytest
import test_runtime

kr_remote = test_runtime.kr_remote  # the fixture that loads the script

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="kr-remote runs only on the Linux microVM (fcntl)")


def _resumable(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    earlier = tmp_path / "work" / "job-old"
    earlier.mkdir(parents=True)
    old = tmp_path / "jobs" / "job-old"
    old.mkdir()
    (old / "workdir").write_text(str(earlier))
    return {"mode": "resume", "resume_job": "job-old"}


def test_two_resumes_of_the_same_job_cannot_run_together(kr_remote, tmp_path, monkeypatch):
    spec = _resumable(kr_remote, tmp_path, monkeypatch)
    _, lock = kr_remote.prepare("job-a", spec, lambda m: None)
    with pytest.raises(kr_remote.JobError, match="already resuming") as raised:
        kr_remote.prepare("job-b", spec, lambda m: None)
    assert raised.value.reason == "job-running"
    lock.close()  # the first job ended: the next resume may go
    _, again = kr_remote.prepare("job-c", spec, lambda m: None)
    again.close()


def test_a_failed_restore_releases_the_resume_lock(kr_remote, tmp_path, monkeypatch):
    spec = _resumable(kr_remote, tmp_path, monkeypatch)
    (tmp_path / "work" / "job-old").rmdir()

    def boom(*args, **kwargs):
        raise kr_remote.JobError("no repo")

    monkeypatch.setattr(kr_remote, "restore_workspace", boom)
    with pytest.raises(kr_remote.JobError, match="no repo"):
        kr_remote.prepare("job-a", spec, lambda m: None)
    monkeypatch.setattr(kr_remote, "restore_workspace", lambda *a, **k: None)
    _, lock = kr_remote.prepare("job-b", spec, lambda m: None)
    lock.close()


def _patch_boto3(monkeypatch, fake):
    """Replace only boto3.client on the real module. Swapping sys.modules["boto3"] let a background import of
    bedrock_agentcore see the fake and stay half built for the worker ("boto3 has no attribute Session")."""
    boto3 = pytest.importorskip("boto3")

    monkeypatch.setattr(boto3, "client", fake.client)


def _fake_token_vault(keys):
    class Client:
        def get_workload_access_token(self, workloadName):
            return {"workloadAccessToken": "w"}

        def get_resource_api_key(self, workloadIdentityToken, resourceCredentialProviderName):
            value = keys[resourceCredentialProviderName]
            if isinstance(value, Exception):
                raise value
            return {"apiKey": value}

    return types.SimpleNamespace(client=lambda *a, **k: Client())


def test_doctor_reads_the_github_token_from_token_vault_not_the_scoped_helper(kr_remote, monkeypatch, capsys):
    # The helper answers only for job repositories (useHttpPath); a request without a path gets nothing,
    # which made `ns doctor` report a missing token on build-52. The doctor must not call it.
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, "v1\n", "")

    monkeypatch.setattr(kr_remote.subprocess, "run", run)
    monkeypatch.setenv("AGENTCORE_GITHUB_CREDENTIAL", "dev-github")
    _patch_boto3(monkeypatch, _fake_token_vault({"kiro-api-key": "k", "dev-github": "ghtoken\n"}))
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    assert kr_remote.cmd_doctor() == 0
    report = json.loads(capsys.readouterr().out)
    assert "/app/git-credential-tokenvault" not in calls
    assert report["github_token"] is True and "ghtoken" not in json.dumps(report)


def test_doctor_reports_a_token_vault_failure_by_type_only(kr_remote, monkeypatch, capsys):
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, "v1\n", ""))
    _patch_boto3(monkeypatch, types.SimpleNamespace(client=lambda *a, **k: 1 / 0))
    assert kr_remote.cmd_doctor() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["github_token"] is False and report["github_token_error"].endswith("ZeroDivisionError")
    assert report["kiro_key_error"] == "ZeroDivisionError"  # the type only, not the message


def test_write_atomic_leaves_no_temp_file_when_it_fails(kr_remote, tmp_path, monkeypatch):
    def fail(src, dst):
        raise OSError("disk")

    monkeypatch.setattr(kr_remote.os, "replace", fail)
    with pytest.raises(OSError):
        kr_remote.write_atomic(tmp_path / "heartbeat", "1")
    assert list(tmp_path.glob("heartbeat*")) == []


def test_write_atomic_temp_names_differ_between_threads(kr_remote, tmp_path, monkeypatch):
    names = []
    real = kr_remote.os.replace
    monkeypatch.setattr(kr_remote.os, "replace", lambda a, b: (names.append(a), real(a, b)))
    kr_remote.write_atomic(tmp_path / "x", "1")
    thread = kr_remote.threading.Thread(target=kr_remote.write_atomic, args=(tmp_path / "x", "2"))
    thread.start()
    thread.join()
    assert len(set(map(str, names))) == 2 and all(str(n).endswith(".tmp") for n in names)


def _half_copy(src, dst):
    dst.write_text("{")
    raise OSError("storage")


def test_restore_removes_a_half_copied_file(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setenv("KR_KIRO_DIR", str(tmp_path / "kiro"))
    saved = tmp_path / "jobs" / "job-old" / "kiro-state" / "sessions"
    saved.mkdir(parents=True)
    (saved / "a.json").write_text("{}")
    monkeypatch.setattr(kr_remote, "copy_with_mtime", _half_copy)
    messages = []
    assert kr_remote.restore_kiro_state("job-old", messages.append) == 0
    assert not list((tmp_path / "kiro").rglob("*.tmp")) and any("could not restore" in m for m in messages)


def test_save_removes_a_half_copied_file(kr_remote, tmp_path, monkeypatch):
    kiro = tmp_path / "kiro"
    (kiro / "sessions").mkdir(parents=True)
    (kiro / "sessions" / "a.json").write_text("{}")
    monkeypatch.setenv("KR_KIRO_DIR", str(kiro))
    monkeypatch.setattr(kr_remote, "copy_with_mtime", _half_copy)
    job = tmp_path / "out"
    job.mkdir()
    assert kr_remote.save_kiro_state(job, time.time() - 10, lambda m: None) == 0
    assert not list(job.rglob("*.tmp"))


def test_prune_removes_the_exit_fallback_of_a_pruned_job(kr_remote, tmp_path):
    old = tmp_path / "jobs" / "job-old"
    old.mkdir()
    (old / "exit_code").write_text("0")
    fallback = kr_remote.exit_fallback_file("job-old")
    fallback.parent.mkdir(parents=True, exist_ok=True)
    fallback.write_text("0")
    kr_remote.prune_old_jobs(days=-1)
    assert not old.exists() and not fallback.exists()


def test_start_spawns_housekeeping_after_the_job_is_placed(kr_remote, monkeypatch):
    order = []
    monkeypatch.setattr(kr_remote, "start_job", lambda job, spec: order.append("start"))
    monkeypatch.setattr(kr_remote, "spawn_housekeeping", lambda: order.append("housekeeping"))
    monkeypatch.setattr(kr_remote, "prune_old_jobs", lambda *a: order.append("inline-prune"))
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO("{}"))
    kr_remote.cmd_start("job-a")
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO("[]"))
    kr_remote.cmd_start_many()
    assert order == ["start", "housekeeping", "housekeeping"]  # the response never waits for a prune pass


def test_housekeeping_runs_detached_and_at_most_once_per_interval(kr_remote, tmp_path, monkeypatch):
    marker = tmp_path / "other" / ".kr-housekeeping"
    monkeypatch.setattr(kr_remote, "HOUSEKEEPING_MARKER", marker)
    marker.parent.mkdir(exist_ok=True)
    spawned = []
    monkeypatch.setattr(kr_remote.subprocess, "Popen", lambda cmd, **kw: spawned.append((cmd, kw)))
    kr_remote.spawn_housekeeping()
    kr_remote.spawn_housekeeping()  # inside the interval: skipped
    assert len(spawned) == 1
    cmd, kw = spawned[0]
    assert cmd[-1] == "_prune" and kw["start_new_session"] is True
    old = time.time() - kr_remote.HOUSEKEEPING_INTERVAL_SECONDS - 5
    import os
    os.utime(marker, (old, old))
    kr_remote.spawn_housekeeping()
    assert len(spawned) == 2


def test_housekeeping_spawn_failure_never_raises(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "HOUSEKEEPING_MARKER", tmp_path / ".kr-housekeeping")

    def broken(*args, **kwargs):
        raise OSError("no fork")

    monkeypatch.setattr(kr_remote.subprocess, "Popen", broken)
    kr_remote.spawn_housekeeping()


def test_the_prune_command_runs_both_passes(kr_remote, monkeypatch):
    calls = []
    monkeypatch.setattr(kr_remote, "prune_old_jobs", lambda *a: calls.append("jobs"))
    monkeypatch.setattr(kr_remote, "prune_finished_worktrees", lambda *a: calls.append("worktrees"))
    monkeypatch.setattr(kr_remote.sys, "argv", ["kr-remote", "_prune"])
    assert kr_remote.main() == 0
    assert calls == ["jobs", "worktrees"]


def test_framed_logs_do_not_echo_an_offset_past_the_end(kr_remote, tmp_path, monkeypatch):
    d = tmp_path / "jobs" / "job-l"
    d.mkdir()
    (d / "output.log").write_bytes(b"abc")
    (d / "exit_code").write_text("0")
    out = io.BytesIO()
    monkeypatch.setattr(kr_remote.sys, "stdout", types.SimpleNamespace(buffer=out))
    assert kr_remote.cmd_logs_framed("job-l", False, 999) == 0
    assert out.getvalue().decode().strip() == f"{kr_remote.END_MARKER} 3 0"


def test_a_closed_client_pipe_is_not_a_traceback(kr_remote, monkeypatch):
    def broken(*args):
        raise BrokenPipeError()

    monkeypatch.setattr(kr_remote, "cmd_logs", broken)
    monkeypatch.setattr(kr_remote.sys, "argv", ["kr-remote", "logs", "job-a"])
    monkeypatch.setattr(kr_remote.os, "dup2", lambda *a: None)
    monkeypatch.setattr(kr_remote.sys, "stdout", types.SimpleNamespace(fileno=lambda: 1))
    assert kr_remote.main() == 1  # no JSON printed to the dead pipe, no exception


def test_a_run_job_records_its_workdir_before_the_worktree_exists(kr_remote, tmp_path, monkeypatch):
    d = tmp_path / "jobs" / "job-w"
    d.mkdir()
    (d / "spec.json").write_text(json.dumps({"mode": "run", "prompt": "p", "repo": {"slug": "a/b"}}))
    seen = {}

    def prepare(job_id, spec, log):
        seen["workdir"] = (d / "workdir").read_text()
        raise kr_remote.JobError("stop here")

    monkeypatch.setattr(kr_remote, "prepare", prepare)
    assert kr_remote.cmd_run("job-w") == 0
    assert seen["workdir"] == str(kr_remote.WORK_ROOT / "job-w")


def test_a_fork_that_cannot_be_reached_says_why(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a: tmp_path)

    def fetch(cache, remote, log, required=True, error=None, fork=""):
        if remote == "origin":  # the origin fetch is the reachability check now (no separate ls-remote)
            error.append("fatal: repository not found")
            return False
        return True

    monkeypatch.setattr(kr_remote, "fetch", fetch)
    spec = {"mode": "run", "prompt": "p", "repo": {"slug": "a/b", "upstream": "u", "fork": "f"}}
    with pytest.raises(kr_remote.JobError, match="repository not found") as raised:
        kr_remote.prepare("job-f", spec, lambda m: None)
    assert raised.value.reason == "fork-unreachable"


def test_a_broken_shared_exec_workspace_is_rebuilt(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    shared = tmp_path / "work" / "exec-a__b"
    (shared / ".git").mkdir(parents=True)
    (shared / "junk").write_text("x")
    added = []

    def git(*args, **kwargs):
        if args[0] == "checkout":
            raise kr_remote.JobError("git checkout failed: broken")
        return subprocess.CompletedProcess(args, 0, "c" * 40 + "\n", "")

    monkeypatch.setattr(kr_remote, "git", git)
    monkeypatch.setattr(kr_remote, "add_worktree", lambda cache, path, commit: added.append(path))
    messages = []
    _, lock = kr_remote.prepare("job-x", {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}},
                                messages.append)
    lock.close()
    assert added == [shared] and not (shared / "junk").exists() and any("rebuilding" in m for m in messages)
