"""Tests for kiro/kr-remote, the job runner that lives inside the microVM image."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"


@pytest.fixture
def kr_remote(tmp_path, monkeypatch):
    # The runtime is Linux-only (fcntl); stub it so the module imports on a Windows laptop.
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    monkeypatch.setenv("KR_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KR_WORK_ROOT", str(tmp_path / "work"))
    loader = importlib.machinery.SourceFileLoader("kr_remote_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.MARKER_DIR = tmp_path / "markers"
    monkeypatch.setattr(module, "load_runtime_env", lambda: None)  # it rewrites HOME and git identity
    monkeypatch.setattr(module.signal, "SIGHUP", 1, raising=False)  # missing on Windows
    (tmp_path / "jobs").mkdir()
    return module


def test_signal_exit_codes_follow_the_shell_convention(kr_remote):
    assert kr_remote.exit_code_of(0) == 0
    assert kr_remote.exit_code_of(3) == 3
    assert kr_remote.exit_code_of(-15) == 143
    assert kr_remote.exit_code_of(-9) == 137


def test_unreadable_heartbeat_is_not_treated_as_stopped(kr_remote, tmp_path):
    job = tmp_path / "jobs" / "job1"
    job.mkdir()
    (job / "heartbeat").write_text("")  # a write caught half-way
    assert kr_remote.job_state("job1") == "running"
    (job / "exit_code").write_text("0")
    assert kr_remote.job_state("job1") == "finished:0"


def test_heartbeat_is_replaced_atomically(kr_remote, tmp_path):
    target = tmp_path / "heartbeat"
    kr_remote.write_atomic(target, "123")
    assert target.read_text() == "123"
    assert not list(tmp_path.glob("*.tmp"))


def test_start_leaves_nothing_behind_when_tmux_fails(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps({"mode": "exec", "command": "true"})))
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=1, stderr="no server", stdout=""))
    with pytest.raises(kr_remote.JobError, match="tmux"):
        kr_remote.cmd_start("job2")
    assert not (tmp_path / "jobs" / "job2").exists()
    assert not (kr_remote.MARKER_DIR / "job2").exists()


def test_workdir_without_a_workspace_is_an_error_not_a_dot(kr_remote, tmp_path, capsys):
    (tmp_path / "jobs" / "job3").mkdir()
    with pytest.raises(kr_remote.JobError, match="no workspace"):
        kr_remote.cmd_workdir("job3")


def test_unexpected_errors_still_print_json(kr_remote, monkeypatch, capsys):
    def boom(job):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(kr_remote, "cmd_workdir", boom)
    monkeypatch.setattr(sys, "argv", ["kr-remote", "workdir", "job4"])
    assert kr_remote.main() == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "disk on fire" in out["error"]


def test_a_terminated_job_still_records_its_exit_code(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job5"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "sleep 99", "repo": {"slug": "a/b"}}))

    def interrupted(*args, **kwargs):
        raise kr_remote.Terminated(15)

    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    monkeypatch.setattr(kr_remote.subprocess, "run", interrupted)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir()
    (kr_remote.MARKER_DIR / "job5").touch()
    kr_remote.cmd_run("job5")
    assert (job / "exit_code").read_text() == "143"
    assert not (kr_remote.MARKER_DIR / "job5").exists()


def test_job_that_overruns_the_time_limit_is_stopped(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job6"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "sleep 99", "repo": {"slug": "a/b"}}))

    def too_slow(*args, **kwargs):
        assert kwargs["timeout"] == kr_remote.JOB_TIMEOUT_SECONDS
        raise kr_remote.subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    monkeypatch.setattr(kr_remote.subprocess, "run", too_slow)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir()
    kr_remote.cmd_run("job6")
    assert (job / "exit_code").read_text() == "124"
    assert "ran longer than" in (job / "output.log").read_text()


def test_framed_logs_round_trip_through_the_client_reader(kr_remote, tmp_path, monkeypatch, capsys):
    import io

    from kiro_remote.commands import FramedReader

    job = tmp_path / "jobs" / "job7"
    job.mkdir()
    payload = b"".join(f"{n}\n".encode() for n in range(20000)) + "日本\r\n".encode() + b"\xff\xfe\n"
    (job / "output.log").write_bytes(payload)
    buffer = io.BytesIO()
    with monkeypatch.context() as patch:
        patch.setattr(kr_remote.sys, "stdout", types.SimpleNamespace(buffer=buffer))
        assert kr_remote.cmd_logs_framed("job7", False, 100) == 0
    reader = FramedReader()
    reader.position = 100
    reader.feed(buffer.getvalue().decode())
    assert reader.exit == "stopped" and reader.position == len(payload)

# ------------------------------------------------------------------ health check, pruning, subfolders


@pytest.fixture
def healthcheck(tmp_path, monkeypatch):
    path = SCRIPT.parent / "healthcheck.py"
    spec = importlib.util.spec_from_file_location("healthcheck_under_test", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PROC_DIR", str(tmp_path / "proc"))
    monkeypatch.setattr(module, "MARKER_DIR", str(tmp_path / "markers"))
    (tmp_path / "proc").mkdir()
    return module


def _fake_process(tmp_path, pid, *args):
    folder = tmp_path / "proc" / str(pid)
    folder.mkdir()
    (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in args) + b"\0")


def test_health_is_busy_only_for_markers_with_a_live_job(healthcheck, tmp_path):
    markers = tmp_path / "markers"
    markers.mkdir()
    (markers / "job-a").touch()
    (markers / "job-b").touch()
    _fake_process(tmp_path, 40, "/usr/bin/tmux", "new-session")
    _fake_process(tmp_path, 41, "/opt/kr/bin/python", "-s", "-E", "/app/kr-remote", "_run", "job-b")
    assert healthcheck._running_job_ids() == {"job-b"}
    assert healthcheck._job_running()
    (markers / "job-b").unlink()  # job-b's marker is gone, job-a's process isn't running
    assert not healthcheck._job_running()


def test_health_is_idle_without_markers(healthcheck):
    assert not healthcheck._job_running()
    assert healthcheck.current_status()["status"] == "Healthy"


def test_finished_jobs_are_pruned_from_shared_storage_after_30_days(kr_remote, tmp_path):
    import os
    import time as _time

    jobs = tmp_path / "jobs"
    old_done, old_running, new_done = (jobs / n for n in ("old-done", "old-running", "new-done"))
    for folder in (old_done, old_running, new_done):
        folder.mkdir()
    (old_done / "exit_code").write_text("0")
    (new_done / "exit_code").write_text("0")
    long_ago = _time.time() - 40 * 86400
    for folder in (old_done, old_running):
        os.utime(folder, (long_ago, long_ago))
    kr_remote.prune_old_jobs()
    assert not old_done.exists() and old_running.exists() and new_done.exists()


def test_exec_runs_in_the_subfolder_it_was_started_from(kr_remote, tmp_path, monkeypatch):
    work = tmp_path / "workspace"
    (work / "frontend").mkdir(parents=True)
    job = tmp_path / "jobs" / "job8"
    job.mkdir()
    spec = {"mode": "exec", "command": "pwd", "repo": {"slug": "a/b"}, "subdir": "frontend"}
    (job / "spec.json").write_text(json.dumps(spec))
    seen = {}
    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (work, None))
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda cmd, **kw: seen.update(kw) or types.SimpleNamespace(
        returncode=0))
    kr_remote.MARKER_DIR.mkdir()
    kr_remote.cmd_run("job8")
    assert seen["cwd"] == str((work / "frontend").resolve())

    spec["subdir"] = "../escape"
    (tmp_path / "jobs" / "job9").mkdir()
    (tmp_path / "jobs" / "job9" / "spec.json").write_text(json.dumps(spec))
    kr_remote.cmd_run("job9")
    assert seen["cwd"] == str(work)
    assert "running at its root" in (tmp_path / "jobs" / "job9" / "output.log").read_text()


def test_a_missing_base_branch_gets_a_plain_error(kr_remote, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a: cache)
    monkeypatch.setattr(kr_remote, "fetch", lambda *a, **k: True)
    monkeypatch.setattr(kr_remote, "git", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="x"))
    spec = {"mode": "run", "base": "no-such", "prompt": "p", "repo": {"slug": "a/b", "upstream": "u", "fork": None}}
    with pytest.raises(kr_remote.JobError, match="branch 'no-such' doesn't exist"):
        kr_remote.prepare("job10", spec, lambda m: None)

def test_cache_setup_is_serialized_so_parallel_jobs_dont_collide(kr_remote, tmp_path, monkeypatch):
    locks = []
    fake_fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda handle, mode: locks.append(mode))
    monkeypatch.setattr(kr_remote, "fcntl", fake_fcntl)
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "repos")
    calls = []
    monkeypatch.setattr(kr_remote, "git", lambda *a, **k: calls.append(a) or types.SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    cache = kr_remote.ensure_cache("a/b", {"origin": "u"}, lambda m: None)
    assert locks == [fake_fcntl.LOCK_EX]            # taken before git init and the config edits
    assert calls[0][:2] == ("init", "--bare") and (tmp_path / "repos" / "a__b.git.lock").exists()
    assert cache == tmp_path / "repos" / "a__b.git"

def test_healthcheck_process_keeps_serving_ping():
    """Run the real script: AgentCore marks the runtime unhealthy if the server exits."""
    import socket
    import subprocess
    import time
    import urllib.request

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**__import__("os").environ, "KR_HEALTH_PORT": str(port)}
    proc = subprocess.Popen([sys.executable, str(SCRIPT.parent / "healthcheck.py")], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        body = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=2) as response:  # nosec B310
                    body = json.load(response)
                break
            except OSError:
                time.sleep(0.2)
        assert proc.poll() is None, f"health check exited: {proc.stderr.read().decode(errors='replace')}"
        assert body and body.get("status") in ("Healthy", "HealthyBusy")
        time.sleep(1)
        assert proc.poll() is None, "health check stopped serving"
    finally:
        proc.kill()
        proc.wait(timeout=10)
