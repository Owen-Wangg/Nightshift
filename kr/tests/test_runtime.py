"""Tests for kiro/kr-remote, the job runner that lives inside the microVM image."""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import sys
import time
import types
import zlib
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"



def _windows_fcntl():
    """A stand-in for fcntl on Windows, where kr-remote never runs: flock is a no-op (the worktree lock)."""
    return types.SimpleNamespace(LOCK_SH=1, LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda handle, mode: None)


@pytest.fixture
def kr_remote(tmp_path, monkeypatch):
    # The runtime is Linux-only (fcntl); stub it so the module imports on a Windows laptop.
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or _windows_fcntl())
    monkeypatch.setenv("KR_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KR_WORK_ROOT", str(tmp_path / "work"))
    loader = importlib.machinery.SourceFileLoader("kr_remote_under_test", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.MARKER_DIR = tmp_path / "markers"
    module.HOUSEKEEPING_MARKER = tmp_path / "work" / ".kr-housekeeping"
    module.HOUSEKEEPING_MARKER.parent.mkdir(exist_ok=True)
    module.HOUSEKEEPING_MARKER.touch()  # a fresh marker: tests start no detached prune process
    module.JOB_REPOS_FILE = None  # never the VM's real allow-list; tests that need it set a temp path
    monkeypatch.setattr(module, "load_runtime_env", lambda: None)  # it rewrites HOME and git identity
    monkeypatch.setattr(module, "session_age_seconds", lambda: None)  # the test host's PID 1 age is not a session's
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
    _patch_runner(kr_remote, monkeypatch, interrupted)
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
    _patch_runner(kr_remote, monkeypatch, too_slow)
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
    old = time.time() - 3600
    os.utime(markers / "job-a", (old, old))
    os.utime(markers / "job-b", (old, old))
    _fake_process(tmp_path, 40, "/usr/bin/tmux", "new-session")
    _fake_process(tmp_path, 41, "/opt/kr/bin/python", "-s", "-E", "/app/kr-remote", "_run", "job-b")
    assert healthcheck._running_job_ids() == {"job-b"}
    assert healthcheck._job_running()
    (markers / "job-b").unlink()  # job-b's marker is gone, job-a's process isn't running
    assert not healthcheck._job_running()
    assert not (markers / "job-a").exists()  # the stale marker was removed


def test_health_counts_a_fresh_marker_before_its_process_exists(healthcheck, tmp_path):
    markers = tmp_path / "markers"
    markers.mkdir()
    (markers / "job-new").touch()
    assert healthcheck._job_running()
    assert (markers / "job-new").exists()


def test_health_is_idle_without_markers(healthcheck):
    assert not healthcheck._job_running()
    assert healthcheck.current_status()["status"] == "Healthy"


def test_finished_and_stopped_jobs_are_pruned_from_shared_storage_after_30_days(kr_remote, tmp_path):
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
    assert not old_done.exists() and not old_running.exists() and new_done.exists()  # stopped jobs go too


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
    _patch_runner(kr_remote, monkeypatch, lambda cmd, **kw: seen.update(kw) or types.SimpleNamespace(returncode=0))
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
    monkeypatch.setattr(kr_remote, "drop_stale_branches", lambda *a, **k: None)  # takes the cache flock (none on Windows)
    monkeypatch.setattr(kr_remote, "git", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="x"))
    spec = {"mode": "run", "base": "no-such", "prompt": "p", "repo": {"slug": "a/b", "upstream": "u", "fork": None}}
    with pytest.raises(kr_remote.JobError, match="branch 'no-such' doesn't exist"):
        kr_remote.prepare("job10", spec, lambda m: None)

def test_cache_setup_is_serialized_so_parallel_jobs_dont_collide(kr_remote, tmp_path, monkeypatch):
    locks = []
    fake_fcntl = types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda handle, mode: locks.append(mode))
    monkeypatch.setattr(kr_remote, "fcntl", fake_fcntl)
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "repos")
    monkeypatch.setattr(kr_remote, "JOB_REPOS_FILE", tmp_path / "kr-job" / "repos")  # the fixture turns it off
    calls = []
    monkeypatch.setattr(kr_remote, "git", lambda *a, **k: calls.append(a) or types.SimpleNamespace(
        returncode=0, stdout="", stderr=""))
    cache = kr_remote.ensure_cache("a/b", {"origin": "u"}, lambda m: None)
    # the allow-list lock (repos.lock, now created with its folder) and the cache lock, both before git init
    assert locks == [fake_fcntl.LOCK_EX, fake_fcntl.LOCK_EX]
    assert calls[0][:2] == ("init", "--bare") and (tmp_path / "repos" / "a__b.git.lock").exists()
    assert cache == tmp_path / "repos" / "a__b.git"

@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="healthcheck.py runs in the Linux image")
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
        proc.stderr.close()


# ------------------------------------------------------------------ job lifecycle, time limit, framing, locking


def _patch_runner(kr_remote, monkeypatch, run):
    """Replace the process runner of cmd_run: `run(cmd, **kw)` returns an object with .returncode."""
    monkeypatch.setattr(kr_remote, "run_job_process", lambda cmd, timeout, **kw: run(cmd, timeout=timeout, **kw).returncode)


def _start_job(kr_remote, monkeypatch, job_id, spec=None, returncode=0):
    """Run `kr-remote start` with tmux replaced by a recorder. Returns the recorded tmux command lines."""
    spec = spec or {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}
    tmux = []
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps(spec)))
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda cmd, **kw: tmux.append(cmd) or types.SimpleNamespace(
        returncode=returncode, stderr="", stdout=""))
    kr_remote.cmd_start(job_id)
    return tmux


def _run_job(kr_remote, tmp_path, monkeypatch, job_id, run, spec=None, prepare=None):
    job = tmp_path / "jobs" / job_id
    job.mkdir()
    spec = spec or {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}
    (job / "spec.json").write_text(json.dumps(spec))
    monkeypatch.setattr(kr_remote, "prepare", prepare or (lambda *a: (tmp_path, None)))
    _patch_runner(kr_remote, monkeypatch, run)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir(exist_ok=True)
    (kr_remote.MARKER_DIR / job_id).touch()
    assert kr_remote.cmd_run(job_id) == 0
    return job


def test_start_writes_the_job_files_marker_and_tmux_session(kr_remote, tmp_path, monkeypatch, capsys):
    tmux = _start_job(kr_remote, monkeypatch, "job-a")
    job = tmp_path / "jobs" / "job-a"
    assert json.loads(capsys.readouterr().out) == {"ok": True, "job": "job-a"}
    assert json.loads((job / "spec.json").read_text())["command"] == "true"
    assert (job / "output.log").read_bytes() == b""
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", (job / "started_at").read_text())
    assert kr_remote.job_state("job-a") == "running"  # fresh heartbeat, no exit code
    assert (kr_remote.MARKER_DIR / "job-a").exists()
    assert not list(job.glob("*.tmp"))
    assert tmux[0][:5] == ["tmux", "new-session", "-d", "-s", "job-a"]
    assert tmux[0][-1].endswith("_run job-a")


def test_start_rejects_bad_ids_unknown_modes_and_duplicates(kr_remote, tmp_path, monkeypatch):
    for bad in ("../x", "1abc", "a b", "a" * 65, ""):
        with pytest.raises(kr_remote.JobError, match="invalid job id"):
            _start_job(kr_remote, monkeypatch, bad)
    with pytest.raises(kr_remote.JobError, match="unknown mode"):
        _start_job(kr_remote, monkeypatch, "job-b", {"mode": "nope"})
    assert not (tmp_path / "jobs" / "job-b").exists()
    _start_job(kr_remote, monkeypatch, "job-c")
    with pytest.raises(kr_remote.JobError, match="already exists"):
        _start_job(kr_remote, monkeypatch, "job-c")
    assert (tmp_path / "jobs" / "job-c" / "spec.json").exists()  # the duplicate attempt didn't remove the job


def _start_many(kr_remote, monkeypatch, items, returncode=0):
    tmux = []
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps(items)))
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda cmd, **kw: tmux.append(cmd) or types.SimpleNamespace(
        returncode=returncode, stderr="no server", stdout=""))
    return tmux


def test_start_many_starts_each_job_like_start_and_reports_each_result(kr_remote, tmp_path, monkeypatch, capsys):
    spec = {"mode": "run", "prompt": "x", "repo": {"slug": "a/b", "upstream": "https://github.com/a/b"}}
    items = [{"job": "job-1", "spec": spec},
             {"job": "job-2", "spec": dict(spec, mode="nope")},
             {"job": "job-3", "spec": dict(spec, protect_tests="yes")},
             {"job": "../x", "spec": spec},
             {"job": "job-5", "spec": spec}]
    tmux = _start_many(kr_remote, monkeypatch, items)
    assert kr_remote.cmd_start_many() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    ok = [r["ok"] for r in out["results"]]
    assert ok == [True, False, False, False, True]
    assert [r["job"] for r in out["results"]] == ["job-1", "job-2", "job-3", "../x", "job-5"]
    assert "unknown mode" in out["results"][1]["error"] and "protect_tests" in out["results"][2]["error"]
    assert "invalid job id" in out["results"][3]["error"]
    assert [t[4] for t in tmux] == ["job-1", "job-5"]
    for job in ("job-1", "job-5"):
        assert json.loads((tmp_path / "jobs" / job / "spec.json").read_text()) == spec
        assert (kr_remote.MARKER_DIR / job).exists()
    for job in ("job-2", "job-3"):
        assert not (tmp_path / "jobs" / job).exists()


def test_start_many_reports_a_duplicate_and_cleans_up_a_failed_tmux_start(kr_remote, tmp_path, monkeypatch, capsys):
    spec = {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}
    _start_job(kr_remote, monkeypatch, "job-a")
    capsys.readouterr()
    _start_many(kr_remote, monkeypatch, [{"job": "job-a", "spec": spec}])
    kr_remote.cmd_start_many()
    assert "already exists" in json.loads(capsys.readouterr().out)["results"][0]["error"]
    _start_many(kr_remote, monkeypatch, [{"job": "job-b", "spec": spec}], returncode=1)
    kr_remote.cmd_start_many()
    assert "could not start the job in tmux" in json.loads(capsys.readouterr().out)["results"][0]["error"]
    assert not (tmp_path / "jobs" / "job-b").exists() and not (kr_remote.MARKER_DIR / "job-b").exists()


def test_start_many_refuses_input_that_is_not_a_list_of_job_specs(kr_remote, monkeypatch):
    for bad in ({"job": "a"}, [{"job": "a"}], [{"spec": {}}], ["a"], [{"job": 1, "spec": {}}]):
        _start_many(kr_remote, monkeypatch, bad)
        with pytest.raises(kr_remote.JobError, match="start-many expects"):
            kr_remote.cmd_start_many()


def test_start_many_is_a_registered_subcommand(kr_remote, monkeypatch, capsys):
    monkeypatch.setattr(kr_remote.sys, "argv", ["kr-remote", "start-many"])
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO("[]"))
    assert kr_remote.main() == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "results": []}


def test_job_state_is_running_stopped_or_finished(kr_remote, tmp_path):
    job = tmp_path / "jobs" / "job-d"
    job.mkdir()
    (job / "heartbeat").write_text(str(int(time.time())))
    assert kr_remote.job_state("job-d") == "running"
    (job / "heartbeat").write_text(str(int(time.time()) - kr_remote.HEARTBEAT_STALE_SECONDS - 5))
    assert kr_remote.job_state("job-d") == "stopped"
    (job / "exit_code").write_text("7")
    assert kr_remote.job_state("job-d") == "finished:7"  # the exit code wins over a stale heartbeat
    assert kr_remote.job_state("never-started") == "stopped"


def test_a_successful_job_records_exit_code_workdir_and_clears_its_marker(kr_remote, tmp_path, monkeypatch):
    seen = {}

    def ok(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return types.SimpleNamespace(returncode=0)

    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-e", ok, {
        "mode": "exec", "command": "echo hi", "repo": {"slug": "a/b"}})
    assert seen["cmd"] == ["bash", "-c", "echo hi"] and seen["cwd"] == str(tmp_path)
    assert seen["timeout"] == kr_remote.JOB_TIMEOUT_SECONDS
    assert (job / "exit_code").read_text() == "0"
    assert (job / "workdir").read_text() == str(tmp_path)
    log = (job / "output.log").read_text()
    assert "[kr] $ echo hi" in log and log.endswith("[kr] finished with exit code 0\n")
    assert not (kr_remote.MARKER_DIR / "job-e").exists()
    assert kr_remote.job_state("job-e") == "finished:0"


def test_run_and_resume_jobs_start_the_agent_with_the_model(kr_remote, tmp_path, monkeypatch):
    commands = []

    def record(cmd, **kw):
        commands.append(cmd)
        return types.SimpleNamespace(returncode=0)

    run_spec = {"mode": "run", "prompt": "p", "model": "m1", "_context": "ctx", "repo": {"slug": "a/b"}}
    _run_job(kr_remote, tmp_path, monkeypatch, "job-f", record, run_spec)
    resume_spec = {"mode": "resume", "prompt": "more", "resume_job": "job-f", "repo": {"slug": "a/b"}}
    _run_job(kr_remote, tmp_path, monkeypatch, "job-g", record, resume_spec)
    assert commands == [["/app/run.sh", "--model", "m1", "chat", "ctx"], ["/app/run.sh", "resume", "more"]]


def test_a_failing_job_keeps_its_exit_code_and_a_killed_one_follows_the_shell_convention(
        kr_remote, tmp_path, monkeypatch):
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-h", lambda *a, **k: types.SimpleNamespace(returncode=3))
    assert (job / "exit_code").read_text() == "3"
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-i", lambda *a, **k: types.SimpleNamespace(returncode=-9))
    assert (job / "exit_code").read_text() == "137"


def test_job_errors_and_crashes_are_written_to_the_log_with_their_codes(kr_remote, tmp_path, monkeypatch):
    def refuse(*args):
        raise kr_remote.JobError("workspace is gone", code=4)

    def crash(*args):
        raise RuntimeError("disk on fire")

    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-j", None, prepare=refuse)
    assert (job / "exit_code").read_text() == "4"
    assert "[kr] error: workspace is gone" in (job / "output.log").read_text()
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-k", None, prepare=crash)
    assert (job / "exit_code").read_text() == "2"
    assert "unexpected error: RuntimeError('disk on fire')" in (job / "output.log").read_text()
    assert not list(kr_remote.MARKER_DIR.iterdir())


def test_job_timeout_defaults_to_eight_hours_and_comes_from_kr_job_timeout(kr_remote, monkeypatch):
    def load():
        loader = importlib.machinery.SourceFileLoader("kr_remote_timeout", str(SCRIPT))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        return module

    monkeypatch.delenv("KR_JOB_TIMEOUT", raising=False)
    assert load().JOB_TIMEOUT_SECONDS == 8 * 3600
    monkeypatch.setenv("KR_JOB_TIMEOUT", "7200")
    assert load().JOB_TIMEOUT_SECONDS == 7200


def test_apply_job_timeout_uses_the_value_from_pid_1_and_ignores_bad_ones(kr_remote, monkeypatch):
    # AgentCore sets runtime variables on PID 1 only; kr-remote copies them in load_runtime_env.
    assert "KR_JOB_TIMEOUT" in kr_remote.RUNTIME_ENV_KEYS
    monkeypatch.setattr(kr_remote, "JOB_TIMEOUT_SECONDS", 8 * 3600)
    for bad in ("", "abc", "0", "-5"):
        monkeypatch.setenv("KR_JOB_TIMEOUT", bad)
        kr_remote.apply_job_timeout()
        assert kr_remote.JOB_TIMEOUT_SECONDS == 8 * 3600, bad
    monkeypatch.setenv("KR_JOB_TIMEOUT", "27000")
    kr_remote.apply_job_timeout()
    assert kr_remote.JOB_TIMEOUT_SECONDS == 27000
    assert kr_remote.timeout_text(27000) == "7 hours 30 minutes" and kr_remote.timeout_text(7200) == "2 hours"

def test_timeout_message_names_the_limit_in_hours(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "JOB_TIMEOUT_SECONDS", 2 * 3600)

    def too_slow(*args, **kwargs):
        assert kwargs["timeout"] == 7200
        raise kr_remote.subprocess.TimeoutExpired("x", 7200)

    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-l", too_slow)
    assert (job / "exit_code").read_text() == "124"
    log = (job / "output.log").read_text()
    assert "the job ran longer than 2 hours and was stopped" in log
    assert log.endswith("[kr] finished with exit code 124\n")
    assert not (kr_remote.MARKER_DIR / "job-l").exists()


def test_a_failed_live_put_after_the_last_line_stays_out_of_the_log(kr_remote, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KR_BUCKET", "b")

    class Broken:
        def put_object(self, **kwargs):
            raise RuntimeError("no network")

    monkeypatch.setattr(kr_remote, "s3_client", lambda: Broken())
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-p", lambda *a, **k: types.SimpleNamespace(returncode=0))
    assert (job / "output.log").read_text().endswith("[kr] finished with exit code 0\n")
    assert "live exit code put failed" in capsys.readouterr().err


def test_live_puts_are_skipped_without_a_bucket(kr_remote, monkeypatch):
    monkeypatch.delenv("KR_BUCKET", raising=False)
    monkeypatch.setattr(kr_remote, "s3_client", lambda: pytest.fail("no S3 call without a bucket"))
    assert kr_remote.put_exit_code_live("job-q", 0, pytest.fail) is False
    assert kr_remote.put_output_final_live("job-q", pytest.fail) is False


def _age(path, days):
    then = time.time() - days * 86400
    os.utime(path, (then, then))


def test_pruning_only_removes_job_folders_older_than_the_limit(kr_remote, tmp_path):
    jobs = tmp_path / "jobs"
    assert kr_remote.JOB_KEEP_DAYS == 30
    names = ["old-done", "just-over", "just-under", "old-running", "old-empty-code", "bad name", "9starts-digit"]
    for name in names:
        (jobs / name).mkdir()
        (jobs / name / "exit_code").write_text("0")
    (jobs / "old-running" / "exit_code").unlink()
    (jobs / "old-empty-code" / "exit_code").write_text("")
    (jobs / "stray-file").write_text("x")
    for name in ("old-done", "just-over", "old-running", "old-empty-code", "bad name", "9starts-digit", "stray-file"):
        _age(jobs / name, 31 if name == "just-over" else 90)  # old-running and old-empty-code: stopped, no live pid
    _age(jobs / "just-under", 29)
    kr_remote.prune_old_jobs()
    survivors = sorted(p.name for p in jobs.iterdir())
    assert survivors == sorted(["just-under", "bad name", "9starts-digit", "stray-file"])
    kr_remote.prune_old_jobs(days=28)  # the limit is a parameter: 29 days is now too old
    assert not (jobs / "just-under").exists() and (jobs / "bad name").exists()


def test_pruning_survives_a_missing_jobs_folder_and_runs_after_start(kr_remote, tmp_path, monkeypatch):
    kr_remote.JOBS_DIR = tmp_path / "does-not-exist"
    kr_remote.prune_old_jobs()  # must not raise
    kr_remote.JOBS_DIR = tmp_path / "jobs"
    old = tmp_path / "jobs" / "old-done"
    old.mkdir()
    (old / "exit_code").write_text("0")
    _age(old, 60)
    _start_job(kr_remote, monkeypatch, "job-m")
    assert old.exists() and (tmp_path / "jobs" / "job-m").exists()  # start no longer waits for the prune
    kr_remote.housekeeping()  # what the detached `_prune` process runs
    assert not old.exists() and (tmp_path / "jobs" / "job-m").exists()


def _framed(kr_remote, monkeypatch, job_id, follow=False, offset=0):
    buffer = io.BytesIO()
    with monkeypatch.context() as patch:
        patch.setattr(kr_remote.sys, "stdout", types.SimpleNamespace(buffer=buffer))
        assert kr_remote.cmd_logs_framed(job_id, follow, offset) == 0
    return buffer.getvalue().decode().splitlines()


def test_framed_blocks_carry_offset_checksum_and_payload(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-n"
    job.mkdir()
    (job / "exit_code").write_text("5")
    size = kr_remote.BLOCK_BYTES
    payload = bytes(range(256)) * (size // 256) + b"tail\n"  # one full block and a short one, with binary bytes
    (job / "output.log").write_bytes(payload)
    lines = _framed(kr_remote, monkeypatch, "job-n")
    assert len(lines) == 3
    position = 0
    for line, expected in zip(lines[:2], (payload[:size], payload[size:])):
        marker, offset, crc, body = line.split(" ")
        assert marker == "__KR_BLK__" and int(offset) == position
        assert crc == f"{zlib.crc32(expected):08x}" and base64.b64decode(body) == expected
        position += len(expected)
    assert lines[2] == f"__KR_END__ {len(payload)} 5"


def test_framed_logs_resume_from_an_offset_and_report_the_job_state(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-o"
    job.mkdir()
    (job / "output.log").write_bytes(b"0123456789")
    lines = _framed(kr_remote, monkeypatch, "job-o", offset=4)
    assert lines[0].startswith("__KR_BLK__ 4 ") and base64.b64decode(lines[0].split(" ")[3]) == b"456789"
    assert lines[1] == "__KR_END__ 10 stopped"  # no heartbeat, no exit code
    assert _framed(kr_remote, monkeypatch, "job-o", offset=10) == ["__KR_END__ 10 stopped"]
    (job / "heartbeat").write_text(str(int(time.time())))
    assert _framed(kr_remote, monkeypatch, "job-o", offset=10) == ["__KR_END__ 10 running"]


def test_framed_follow_streams_until_the_job_finishes_and_drains_the_last_line(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-p"
    job.mkdir()
    (job / "heartbeat").write_text(str(int(time.time())))
    (job / "output.log").write_bytes(b"first\n")

    finished = []

    def finish_meanwhile(seconds):
        # time.sleep is patched on the shared time module, so a thread left over from another test can
        # call this too: act only once.
        if finished:
            return
        finished.append(True)
        with open(job / "output.log", "ab") as log:
            log.write(b"last\n")  # written before the exit code, as cmd_run does
        (job / "exit_code").write_text("0")

    monkeypatch.setattr(kr_remote.time, "sleep", finish_meanwhile)
    lines = _framed(kr_remote, monkeypatch, "job-p", follow=True)
    bodies = b"".join(base64.b64decode(line.split(" ")[3]) for line in lines[:-1])
    assert bodies == b"first\nlast\n" and lines[-1] == "__KR_END__ 11 0"


def test_framed_logs_for_an_unknown_job_is_an_error(kr_remote):
    with pytest.raises(kr_remote.JobError, match="no job nope"):
        kr_remote.cmd_logs_framed("nope", False, 0)
    with pytest.raises(kr_remote.JobError, match="invalid job id"):
        kr_remote.cmd_logs_framed("../etc", False, 0)


def test_the_client_rejects_framed_output_that_lost_or_changed_a_block(kr_remote, tmp_path, monkeypatch):
    from kiro_remote.commands import Desync, FramedReader

    job = tmp_path / "jobs" / "job-q"
    job.mkdir()
    (job / "output.log").write_bytes(b"x" * (kr_remote.BLOCK_BYTES + 10))
    first, second, end = _framed(kr_remote, monkeypatch, "job-q")

    def read(*lines):
        reader = FramedReader()
        reader.feed("".join(line + "\n" for line in lines))
        return reader

    assert read(first, second, end).exit == "stopped"
    with pytest.raises(Desync):
        read(second)  # the first block never arrived
    with pytest.raises(Desync):
        read(first, end)  # output ended before all of it arrived
    marker, offset, crc, body = first.split(" ")
    flipped = base64.b64encode(b"y" + base64.b64decode(body)[1:]).decode()
    with pytest.raises(Desync):
        read(f"{marker} {offset} {crc} {flipped}")


def test_unframed_logs_end_with_the_exit_marker(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-r"
    job.mkdir()
    (job / "output.log").write_bytes(b"hello\n")
    (job / "exit_code").write_text("0")
    buffer = io.BytesIO()
    monkeypatch.setattr(kr_remote.sys, "stdout", types.SimpleNamespace(buffer=buffer))
    kr_remote.cmd_logs("job-r", False, 2)
    assert buffer.getvalue() == b"llo\n\n__KR_EXIT__ 0\n"


def test_status_lists_jobs_newest_first_with_their_state(kr_remote, tmp_path, capsys):
    for name, started, code in (("job-s", "2025-01-01T00:00:00Z", "0"), ("job-t", "2025-02-01T00:00:00Z", None)):
        job = tmp_path / "jobs" / name
        job.mkdir()
        (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "make", "repo": {"slug": "a/b"}}))
        (job / "started_at").write_text(started)
        if code is not None:
            (job / "exit_code").write_text(code)
        else:
            (job / "heartbeat").write_text(str(int(time.time())))
    (tmp_path / "jobs" / "no-spec").mkdir()
    (tmp_path / "jobs" / "bad-spec").mkdir()
    (tmp_path / "jobs" / "bad-spec" / "spec.json").write_text("{")
    kr_remote.cmd_status()
    jobs = json.loads(capsys.readouterr().out)
    assert [(j["id"], j["state"], j["summary"]) for j in jobs] == [
        ("job-t", "running", "make"), ("job-s", "finished:0", "make")]


class _FakeFcntl:
    """flock that behaves like the real one for separate open files: one holder at a time per path."""

    LOCK_EX, LOCK_NB = 2, 4

    def __init__(self):
        self.held = {}
        self.calls = []

    def flock(self, handle, mode):
        self.calls.append(mode)
        if self.held.get(handle.name) not in (None, handle) and mode & self.LOCK_NB:
            raise BlockingIOError
        self.held[handle.name] = handle


def _exec_prepare_setup(kr_remote, tmp_path, monkeypatch):
    fake = _FakeFcntl()
    monkeypatch.setattr(kr_remote, "fcntl", fake)
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "repos")
    commands = []
    monkeypatch.setattr(kr_remote, "git", lambda *a, **k: commands.append(a) or types.SimpleNamespace(
        returncode=0, stdout="abc123def456\n", stderr=""))
    monkeypatch.setattr(kr_remote, "add_worktree", lambda cache, path, commit: path.mkdir(parents=True))
    return fake, commands


def test_exec_jobs_share_one_workspace_per_repository_while_nobody_holds_it(kr_remote, tmp_path, monkeypatch):
    fake, _ = _exec_prepare_setup(kr_remote, tmp_path, monkeypatch)
    spec = {"mode": "exec", "repo": {"slug": "a/b"}}
    workdir, lock = kr_remote.prepare("job-u", spec, lambda m: None)
    assert workdir == tmp_path / "work" / "exec-a__b" and lock is not None and not lock.closed
    assert fake.calls == [fake.LOCK_EX | fake.LOCK_NB]  # never blocks waiting for the other job
    assert (tmp_path / "work" / "exec-a__b.lock").exists()
    lock.close()


def test_a_second_exec_job_gets_the_next_numbered_slot_and_its_own_lock(kr_remote, tmp_path, monkeypatch):
    _exec_prepare_setup(kr_remote, tmp_path, monkeypatch)
    messages = []
    spec = {"mode": "exec", "repo": {"slug": "a/b"}}
    first, first_lock = kr_remote.prepare("job-v", spec, messages.append)
    second, second_lock = kr_remote.prepare("job-w", spec, messages.append)
    assert second == tmp_path / "work" / "exec-a__b~1" and second != first
    assert second_lock is not None
    assert any("using warm workspace exec-a__b~1" in m for m in messages)
    first_lock.close()
    second_lock.close()


def test_a_reused_exec_workspace_is_cleaned_but_keeps_dependency_folders(kr_remote, tmp_path, monkeypatch):
    _, commands = _exec_prepare_setup(kr_remote, tmp_path, monkeypatch)
    shared = tmp_path / "work" / "exec-a__b"
    (shared / ".git").mkdir(parents=True)
    workdir, lock = kr_remote.prepare("job-x", {"mode": "exec", "repo": {"slug": "a/b"}}, lambda m: None)
    lock.close()
    assert workdir == shared
    assert ("checkout", "--quiet", "--force", "--detach", "abc123def456") in commands
    clean = next(c for c in commands if c[0] == "clean")
    for keep in kr_remote.KEEP_ON_CLEAN:
        assert clean[clean.index(keep) - 1] == "-e"


def test_the_workspace_lock_is_released_when_the_job_ends(kr_remote, tmp_path, monkeypatch):
    class Lock:
        closed = False

        def close(self):
            self.closed = True

    lock = Lock()
    _run_job(kr_remote, tmp_path, monkeypatch, "job-y", lambda *a, **k: types.SimpleNamespace(returncode=0),
             prepare=lambda *a: (tmp_path, lock))
    assert lock.closed
    lock = Lock()
    _run_job(kr_remote, tmp_path, monkeypatch, "job-z", lambda *a, **k: (_ for _ in ()).throw(
        kr_remote.Terminated(15)), prepare=lambda *a: (tmp_path, lock))
    assert lock.closed


@pytest.mark.skipif(os.name == "nt", reason="kr-remote runs only in the Linux image (fcntl)")
def test_resume_reuses_the_earlier_workspace_only_when_it_is_under_the_work_root(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    earlier = tmp_path / "work" / "job-old"
    earlier.mkdir(parents=True)
    old_job = tmp_path / "jobs" / "job-old"
    old_job.mkdir()
    (old_job / "workdir").write_text(str(earlier))
    spec = {"mode": "resume", "resume_job": "job-old"}
    workdir, lock = kr_remote.prepare("job-new", spec, lambda m: None)
    assert workdir == earlier
    lock.close()
    (old_job / "workdir").write_text(str(tmp_path))  # outside the work root
    with pytest.raises(kr_remote.JobError, match="workspace is gone") as raised:
        kr_remote.prepare("job-new", spec, lambda m: None)
    assert raised.value.code == 4 and raised.value.reason == "workspace-gone"


def test_resume_rejects_a_sibling_folder_that_only_shares_the_work_root_prefix(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    sibling = tmp_path / "work-other" / "job-old"  # starts with ".../work" but is not inside it
    sibling.mkdir(parents=True)
    old_job = tmp_path / "jobs" / "job-old"
    old_job.mkdir()
    (old_job / "workdir").write_text(str(sibling))
    with pytest.raises(kr_remote.JobError, match="workspace is gone"):
        kr_remote.prepare("job-new", {"mode": "resume", "resume_job": "job-old"}, lambda m: None)


def test_the_exit_code_is_written_atomically(kr_remote, tmp_path, monkeypatch):
    replaced = []
    real_replace = os.replace
    monkeypatch.setattr(kr_remote.os, "replace", lambda src, dst: (replaced.append(Path(dst).name),
                                                                    real_replace(src, dst)))
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-atomic", lambda *a, **k: types.SimpleNamespace(
        returncode=124))
    assert "exit_code" in replaced
    assert (job / "exit_code").read_text() == "124"
    assert not list(job.glob("*.tmp"))


def test_start_with_an_existing_job_id_is_decided_by_mkdir_not_a_prior_check(kr_remote, tmp_path, monkeypatch):
    _start_job(kr_remote, monkeypatch, "job-race")
    # Another start created the folder after this one's existence check: the answer must still be a clean error.
    monkeypatch.setattr(kr_remote.Path, "exists", lambda self: False)
    with pytest.raises(kr_remote.JobError, match="already exists"):
        _start_job(kr_remote, monkeypatch, "job-race")
    assert (tmp_path / "jobs" / "job-race" / "spec.json").read_text()  # the first job is untouched


def _git(cwd, *args):
    import subprocess
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout


def _push_check_job(kr_remote, tmp_path, monkeypatch, job_id, branch, commit, push, mode="run"):
    """Run a job in a real git repo whose fake agent optionally creates `branch`, commits and pushes."""
    import subprocess
    real_run = subprocess.run
    remote, work = tmp_path / "remote.git", tmp_path / "repo"
    _git(tmp_path, "init", "--bare", "-q", str(remote))
    _git(tmp_path, "init", "-q", str(work))
    _git(work, "commit", "-q", "--allow-empty", "-m", "start")
    _git(work, "remote", "add", "origin", str(remote))

    def agent(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return real_run(cmd, **kw)
        if branch:
            _git(work, "switch", "-q", "-c", branch)
            if commit:
                _git(work, "commit", "-q", "--allow-empty", "-m", "work")
            if push:
                _git(work, "push", "-q", "origin", branch)
        return types.SimpleNamespace(returncode=0)

    spec = {"mode": mode, "prompt": "p", "_context": "c", "repo": {"slug": "a/b"}}
    job = _run_job(kr_remote, tmp_path, monkeypatch, job_id, agent, spec, prepare=lambda *a: (work, None))
    return (job / "exit_code").read_text(), (job / "output.log").read_text()


def test_a_job_with_commits_on_an_unpushed_agent_branch_exits_with_5(kr_remote, tmp_path, monkeypatch):
    code, log = _push_check_job(kr_remote, tmp_path, monkeypatch, "job-p1", "agent/x", commit=True, push=False)
    assert code == str(kr_remote.EXIT_NOT_PUSHED) == "5"
    assert "branch agent/x has commits but is not on origin" in log


def test_a_pushed_agent_branch_keeps_exit_code_0(kr_remote, tmp_path, monkeypatch):
    code, log = _push_check_job(kr_remote, tmp_path, monkeypatch, "job-p2", "agent/x", commit=True, push=True)
    assert code == "0" and "not on origin" not in log


@pytest.mark.parametrize("branch,commit", [(None, False), ("agent/x", False), ("feature/y", False)])
def test_jobs_without_new_commits_are_not_checked(kr_remote, tmp_path, monkeypatch, branch, commit):
    code, log = _push_check_job(kr_remote, tmp_path, monkeypatch, "job-p3", branch, commit=commit, push=False)
    assert code == "0" and "not on origin" not in log


def _run_job_and_capture_env(kr_remote, tmp_path, monkeypatch, name, spec, inherited=None):
    job = tmp_path / "jobs" / name
    job.mkdir()
    (job / "spec.json").write_text(json.dumps(spec))
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["env"] = kwargs["env"]
        return types.SimpleNamespace(returncode=0)

    if inherited is not None:
        monkeypatch.setenv("KR_GUARD_PROTECT_TESTS", inherited)
    else:
        monkeypatch.delenv("KR_GUARD_PROTECT_TESTS", raising=False)
    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    _patch_runner(kr_remote, monkeypatch, fake_run)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir(exist_ok=True)
    kr_remote.cmd_run(name)
    return seen["env"]


def test_protect_tests_true_exports_the_guard_variable(kr_remote, tmp_path, monkeypatch):
    spec = {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}, "protect_tests": True}
    env = _run_job_and_capture_env(kr_remote, tmp_path, monkeypatch, "pt1", spec)
    assert env["KR_GUARD_PROTECT_TESTS"] == "1"


@pytest.mark.parametrize("extra", [{}, {"protect_tests": False}])
def test_guard_variable_is_absent_unless_protect_tests_is_true(kr_remote, tmp_path, monkeypatch, extra):
    spec = {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}, **extra}
    # Even a value left in the runtime's own environment must not leak into the job.
    env = _run_job_and_capture_env(kr_remote, tmp_path, monkeypatch, "pt2", spec, inherited="1")
    assert "KR_GUARD_PROTECT_TESTS" not in env


@pytest.mark.parametrize("value", ["true", "1", 1, 0, None, "", [True], {"a": 1}])
def test_start_rejects_a_non_boolean_protect_tests(kr_remote, tmp_path, monkeypatch, value):
    spec = {"mode": "run", "prompt": "x", "repo": {"slug": "a/b"}, "protect_tests": value}
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(kr_remote.JobError, match="protect_tests"):
        kr_remote.cmd_start("pt3")
    assert not (tmp_path / "jobs" / "pt3").exists()


@pytest.mark.parametrize("value", [True, False])
def test_start_accepts_a_boolean_protect_tests(kr_remote, tmp_path, monkeypatch, value):
    spec = {"mode": "exec", "command": "true", "protect_tests": value}
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps(spec)))
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda *a, **k: types.SimpleNamespace(
        returncode=0, stderr="", stdout=""))
    kr_remote.cmd_start("pt4")
    assert json.loads((tmp_path / "jobs" / "pt4" / "spec.json").read_text())["protect_tests"] is value


# ------------------------------------------------------------------ status speed, heartbeat, fetch retry


def _make_jobs(root, count):
    for i in range(count):
        job = root / f"j20250101-{i // 60:02d}{i % 60:02d}00-{i:04x}"
        job.mkdir()
        (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "make", "repo": {"slug": "a/b"}}))
        (job / "started_at").write_text(f"2025-01-01T{i // 3600:02d}:{i // 60 % 60:02d}:{i % 60:02d}Z")
        (job / "exit_code").write_text("0")


def test_status_reads_only_the_newest_folders_from_300(kr_remote, tmp_path, capsys, monkeypatch):
    _make_jobs(tmp_path / "jobs", 300)
    reads = []
    original = Path.read_text

    def counting(self, *args, **kwargs):
        reads.append(self.name)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting)
    started = time.perf_counter()
    kr_remote.cmd_status()
    elapsed = time.perf_counter() - started
    jobs = json.loads(capsys.readouterr().out)
    assert len(jobs) == 50
    assert jobs[0]["id"] == max(p.name for p in (tmp_path / "jobs").iterdir())
    assert reads.count("spec.json") == 50  # not 300
    print(f"status over 300 folders: {len(reads)} file reads, {elapsed * 1000:.0f} ms")
    assert len(reads) <= 50 * 5


def test_status_limit_skips_unreadable_folders_and_does_not_prune(kr_remote, tmp_path, capsys):
    _make_jobs(tmp_path / "jobs", 5)
    (tmp_path / "jobs" / "j29990101-000000-zzzz").mkdir()  # newest name, no spec: skipped
    old = tmp_path / "jobs" / "j20250101-000000-0000"
    _age(old, 90)
    kr_remote.cmd_status(limit=3)
    assert len(json.loads(capsys.readouterr().out)) == 3
    assert old.exists()  # pruning runs in start only


def _alive_job(kr_remote, tmp_path, monkeypatch, pid, boot="boot-1", cmdline=None):
    job = tmp_path / "jobs" / "job-p"
    job.mkdir()
    (job / "heartbeat").write_text(str(int(time.time()) - 1000))
    (job / "pid").write_text(f"{pid} {boot}")
    boot_file = tmp_path / "boot_id"
    boot_file.write_text("boot-1\n")
    monkeypatch.setattr(kr_remote, "BOOT_ID_FILE", boot_file)
    if cmdline is not None:
        monkeypatch.setattr(kr_remote.os, "kill", lambda pid, sig: None)
        real = Path.read_bytes
        monkeypatch.setattr(Path, "read_bytes",
                            lambda self: cmdline if self.name == "cmdline" else real(self))


def test_stale_heartbeat_with_a_live_job_process_is_still_running(kr_remote, tmp_path, monkeypatch):
    _alive_job(kr_remote, tmp_path, monkeypatch, 4242, cmdline=b"python\0/app/kr-remote\0_run\0job-p\0")
    assert kr_remote.job_state("job-p") == "running"


def test_stale_heartbeat_is_stopped_for_dead_recycled_or_foreign_boot_pids(kr_remote, tmp_path, monkeypatch):
    _alive_job(kr_remote, tmp_path, monkeypatch, 4242, cmdline=b"sleep\0100\0")  # PID reused
    assert kr_remote.job_state("job-p") == "stopped"
    (tmp_path / "jobs" / "job-p" / "pid").write_text("4242 boot-OLD")  # earlier microVM
    assert kr_remote.job_state("job-p") == "stopped"
    (tmp_path / "jobs" / "job-p" / "pid").write_text("not a pid")
    assert kr_remote.job_state("job-p") == "stopped"


def test_real_dead_pid_is_stopped(kr_remote, tmp_path, monkeypatch):
    import subprocess
    proc = subprocess.Popen(["true"])
    proc.wait()
    _alive_job(kr_remote, tmp_path, monkeypatch, proc.pid)
    assert kr_remote.job_state("job-p") == "stopped"


def test_run_records_its_pid_and_boot_id(kr_remote, tmp_path, monkeypatch):
    boot_file = tmp_path / "boot_id"
    boot_file.write_text("boot-9\n")
    monkeypatch.setattr(kr_remote, "BOOT_ID_FILE", boot_file)
    _run_job(kr_remote, tmp_path, monkeypatch, "job-q", lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert (tmp_path / "jobs" / "job-q" / "pid").read_text() == f"{os.getpid()} boot-9"


def test_heartbeat_failures_are_logged_once_and_the_loop_continues(kr_remote, tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(kr_remote, "HEARTBEAT_SECONDS", 0)
    calls = []

    def failing(path, text):
        calls.append(text)
        if len(calls) >= 3:
            stop.set()
        raise OSError("storage stalled")

    monkeypatch.setattr(kr_remote, "write_atomic", failing)
    stop = threading.Event()
    logged = []
    kr_remote.heartbeat(tmp_path / "hb", stop, logged.append)
    assert len(calls) == 3
    assert len(logged) == 1 and "storage stalled" in logged[0]


def _git_results(kr_remote, monkeypatch, codes):
    calls, logs, sleeps = [], [], []
    results = iter(codes)

    def fake_git(*args, **kwargs):
        calls.append(args)
        return types.SimpleNamespace(returncode=next(results), stderr="boom", stdout="")

    monkeypatch.setattr(kr_remote, "git", fake_git)
    monkeypatch.setattr(kr_remote.time, "sleep", sleeps.append)
    return calls, logs, sleeps


def test_fetch_retries_with_backoff_and_logs_each_retry(kr_remote, tmp_path, monkeypatch):
    calls, logs, sleeps = _git_results(kr_remote, monkeypatch, [1, 1, 0])
    assert kr_remote.fetch(tmp_path, "upstream", logs.append) is True
    assert len(calls) == 3 and sleeps == [1, 3]
    assert sum("retry" in line for line in logs) == 2


def test_fetch_fails_after_three_retries(kr_remote, tmp_path, monkeypatch):
    calls, logs, sleeps = _git_results(kr_remote, monkeypatch, [1, 1, 1, 1])
    with pytest.raises(kr_remote.JobError) as error:
        kr_remote.fetch(tmp_path, "upstream", logs.append)
    assert error.value.reason == "fetch-failed"
    assert len(calls) == 4 and sleeps == [1, 3, 9]
    _, _, sleeps = _git_results(kr_remote, monkeypatch, [1, 1, 1, 1])
    assert kr_remote.fetch(tmp_path, "upstream", logs.append, required=False) is False


# ------------------------------------------------------------------ runner lifecycle fixes


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers kill 0
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _wait_for(path, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return int(path.read_text().strip())
        time.sleep(0.05)
    raise AssertionError(f"{path} was not written")


def _gone(pid, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    return not _alive(pid)


posix_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="process groups on Linux")


@posix_only
@pytest.mark.parametrize("script", ["sleep 300 & echo $! > {pid}; wait",
                                    "trap '' TERM; (trap '' TERM; sleep 300) & echo $! > {pid}; wait"])
def test_a_timeout_stops_grandchildren_too_even_when_they_ignore_sigterm(kr_remote, tmp_path, monkeypatch, script):
    monkeypatch.setattr(kr_remote, "KILL_GRACE_SECONDS", 1)
    pidfile = tmp_path / "pid"
    with pytest.raises(kr_remote.subprocess.TimeoutExpired):
        kr_remote.run_job_process(["bash", "-c", script.format(pid=pidfile)], 1)
    assert _gone(_wait_for(pidfile)), "the grandchild kept running after the timeout"


@posix_only
def test_sigterm_stops_the_job_group_and_records_143(kr_remote, tmp_path, monkeypatch):
    import signal
    import threading

    monkeypatch.setattr(kr_remote, "KILL_GRACE_SECONDS", 1)
    pidfile = tmp_path / "pid"
    spec = {"mode": "exec", "command": f"sleep 300 & echo $! > {pidfile}; wait", "repo": {"slug": "a/b"}}
    # A unique id: the end-of-job sweep kills every process on the VM whose environment holds KR_JOB_ID=<id>, so
    # two suites run at once (tools/check.sh runs Python 3.12 and 3.10 together) must not share it.
    job_id = f"job-term-{os.getpid()}"
    job = tmp_path / "jobs" / job_id
    job.mkdir()
    (job / "spec.json").write_text(json.dumps(spec))
    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    kr_remote.MARKER_DIR.mkdir(exist_ok=True)
    saved = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        def send():
            _wait_for(pidfile)
            os.kill(os.getpid(), signal.SIGTERM)

        timer = threading.Thread(target=send)
        timer.start()
        kr_remote.cmd_run(job_id)
        timer.join()
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler)
    assert (job / "exit_code").read_text() == "143"
    assert _gone(int(pidfile.read_text()))


def test_a_sigterm_during_the_push_check_is_not_swallowed(kr_remote, tmp_path, monkeypatch):
    def terminated(*args):
        raise kr_remote.Terminated(15)

    monkeypatch.setattr(kr_remote, "git_read", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="abc\n",
                                                                                      stderr=""))
    monkeypatch.setattr(kr_remote, "unpushed_work", terminated)
    spec = {"mode": "run", "prompt": "p", "_context": "c", "repo": {"slug": "a/b"}}
    job = _run_job(kr_remote, tmp_path, monkeypatch, "job-swallow", lambda *a, **k: types.SimpleNamespace(
        returncode=0), spec)
    assert (job / "exit_code").read_text() == "143"
    assert not issubclass(kr_remote.Terminated, Exception)


def test_finishing_logs_the_last_line_then_writes_the_exit_code_and_ignores_signals(kr_remote, tmp_path, monkeypatch):
    import signal

    events = []
    real_write = kr_remote.write_atomic
    monkeypatch.setattr(kr_remote, "write_atomic", lambda path, text: (
        events.append(("write", path.name, "finished with" in (path.parent / "output.log").read_text())),
        real_write(path, text))[1])
    job = tmp_path / "jobs" / "job-fin"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}))
    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    _patch_runner(kr_remote, monkeypatch, lambda *a, **k: types.SimpleNamespace(returncode=0))
    monkeypatch.setattr(kr_remote.signal, "signal", lambda n, h: events.append(("signal", n, h)))
    kr_remote.MARKER_DIR.mkdir(exist_ok=True)
    kr_remote.cmd_run("job-fin")
    exit_write = events.index(("write", "exit_code", True))  # the final log line goes before the exit code
    for number in (signal.SIGTERM, signal.SIGINT):
        assert events.index(("signal", number, signal.SIG_IGN)) < exit_write
    assert (job / "exit_code").read_text() == "0"


def _agent_job(kr_remote, tmp_path, monkeypatch, job_id, script):
    """A run job in a real repo with an `origin`; script(work, remote) plays the agent. Returns (exit, log)."""
    remote, work = tmp_path / "remote.git", tmp_path / "repo"
    _git(tmp_path, "init", "--bare", "-q", str(remote))
    _git(tmp_path, "init", "-q", str(work))
    _git(work, "commit", "-q", "--allow-empty", "-m", "start")
    _git(work, "remote", "add", "origin", str(remote))

    def agent(cmd, **kw):
        script(work, remote)
        return types.SimpleNamespace(returncode=0)

    spec = {"mode": "run", "prompt": "p", "_context": "c", "repo": {"slug": "a/b"}}
    job = _run_job(kr_remote, tmp_path, monkeypatch, job_id, agent, spec, prepare=lambda *a: (work, None))
    return (job / "exit_code").read_text(), (job / "output.log").read_text()


def test_a_suffix_match_on_another_remote_branch_does_not_count_as_pushed(kr_remote, tmp_path, monkeypatch):
    def script(work, remote):
        _git(work, "switch", "-q", "-c", "agent/foo")
        _git(work, "commit", "-q", "--allow-empty", "-m", "work")
        _git(work, "push", "-q", "origin", "agent/foo:team/agent/foo")

    code, log = _agent_job(kr_remote, tmp_path, monkeypatch, "job-sfx", script)
    assert code == "5" and "branch agent/foo has commits but is not on origin" in log


def test_a_branch_whose_latest_commit_was_not_pushed_exits_with_5(kr_remote, tmp_path, monkeypatch):
    def script(work, remote):
        _git(work, "switch", "-q", "-c", "agent/foo")
        _git(work, "commit", "-q", "--allow-empty", "-m", "one")
        _git(work, "push", "-q", "origin", "agent/foo")
        _git(work, "commit", "-q", "--allow-empty", "-m", "two")

    code, log = _agent_job(kr_remote, tmp_path, monkeypatch, "job-stale", script)
    assert code == "5" and "agent/foo has commits that are not on origin" in log


@pytest.mark.parametrize("detach", [False, True])
def test_commits_on_any_branch_or_a_detached_head_must_be_on_origin(kr_remote, tmp_path, monkeypatch, detach):
    def script(work, remote):
        _git(work, "switch", "-q", "--detach") if detach else _git(work, "switch", "-q", "-c", "feature/y")
        _git(work, "commit", "-q", "--allow-empty", "-m", "work")

    code, log = _agent_job(kr_remote, tmp_path, monkeypatch, "job-any", script)
    assert code == "5" and "not contained in any origin ref" in log


def test_commits_contained_in_an_origin_ref_and_uncommitted_files_are_not_fatal(kr_remote, tmp_path, monkeypatch):
    def script(work, remote):
        _git(work, "switch", "-q", "-c", "feature/y")
        _git(work, "commit", "-q", "--allow-empty", "-m", "work")
        _git(work, "push", "-q", "origin", "feature/y:refs/heads/elsewhere")  # contained in another origin ref
        (work / "scratch.txt").write_text("x")

    code, log = _agent_job(kr_remote, tmp_path, monkeypatch, "job-warn", script)
    assert code == "0" and "uncommitted changes" in log and "error:" not in log


@posix_only
def test_a_fork_job_can_start_from_a_base_branch_that_only_exists_on_the_fork(kr_remote, tmp_path, monkeypatch):
    up, fork, seed = tmp_path / "up.git", tmp_path / "fork.git", tmp_path / "seed"
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(up))
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(fork))
    _git(tmp_path, "init", "-q", "-b", "main", str(seed))
    _git(seed, "commit", "-q", "--allow-empty", "-m", "base")
    _git(seed, "push", "-q", str(up), "main")
    _git(seed, "push", "-q", str(fork), "main")
    _git(seed, "switch", "-q", "-c", "agent/prev")
    _git(seed, "commit", "-q", "--allow-empty", "-m", "earlier job")
    _git(seed, "push", "-q", str(fork), "agent/prev")
    wanted = _git(seed, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "cache")
    repo = {"slug": "own/proj", "upstream": str(up), "fork": str(fork)}
    spec = {"mode": "run", "base": "agent/prev", "prompt": "do it", "repo": repo}
    workdir, _ = kr_remote.prepare("job-fork", spec, lambda m: None)
    assert _git(workdir, "rev-parse", "HEAD").strip() == wanted
    assert "detached at origin/agent/prev" in spec["_context"] and "not found on upstream" in spec["_context"]
    spec = {"mode": "run", "prompt": "do it", "repo": repo}
    kr_remote.prepare("job-main", spec, lambda m: None)
    assert "detached at upstream/main" in spec["_context"] and "not found on upstream" not in spec["_context"]
    with pytest.raises(kr_remote.JobError, match="doesn't exist"):
        kr_remote.prepare("job-none", {**spec, "base": "agent/none"}, lambda m: None)


def test_start_publishes_a_complete_job_folder_in_one_rename(kr_remote, tmp_path, monkeypatch):
    seen = {}
    real_rename = os.rename

    def check(src, dst):
        folder = Path(src)
        seen["files"] = sorted(p.name for p in folder.iterdir())
        seen["listed"] = [p.name for p in (tmp_path / "jobs").iterdir()]
        seen["dst_exists"] = Path(dst).exists()
        real_rename(src, dst)

    monkeypatch.setattr(kr_remote.os, "rename", check)
    _start_job(kr_remote, monkeypatch, "job-atom")
    assert {"spec.json", "heartbeat", "output.log", "started_at"} <= set(seen["files"])
    assert seen["dst_exists"] is False and "job-atom" not in seen["listed"]
    assert kr_remote.job_state("job-atom") == "running"
    assert [p.name for p in (tmp_path / "jobs").iterdir()] == ["job-atom"]  # no staging folder left behind


def test_a_failed_start_removes_its_staging_folder(kr_remote, tmp_path, monkeypatch):
    with pytest.raises(kr_remote.JobError, match="tmux"):
        _start_job(kr_remote, monkeypatch, "job-fail", returncode=1)
    assert list((tmp_path / "jobs").iterdir()) == []


def test_pruning_removes_the_job_worktree_and_bundle_ref_and_stale_staging_folders(kr_remote, tmp_path, monkeypatch):
    cache = tmp_path / "cache" / "a__b.git"
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "cache")
    _git(tmp_path, "init", "--bare", "-q", str(cache))
    seed = tmp_path / "seed"
    _git(tmp_path, "init", "-q", str(seed))
    _git(seed, "commit", "-q", "--allow-empty", "-m", "x")
    _git(seed, "push", "-q", str(cache), "HEAD:refs/kr/jobs/old-job")
    workdir = kr_remote.WORK_ROOT / "old-job"
    kr_remote.add_worktree(cache, workdir, "refs/kr/jobs/old-job")
    job = tmp_path / "jobs" / "old-job"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "x", "repo": {"slug": "a/b"}}))
    (job / "workdir").write_text(str(workdir))
    stale = tmp_path / "jobs" / ".start-old-xyz"
    stale.mkdir()
    for path in (job, stale):
        _age(path, 40)
    kr_remote.prune_old_jobs()
    assert not job.exists() and not workdir.exists() and not stale.exists()
    assert _git(cache, "for-each-ref", "refs/kr/jobs/").strip() == ""
    assert "old-job" not in _git(cache, "worktree", "list")


def test_a_failed_bundle_download_leaves_no_file_in_tmp(kr_remote, tmp_path, monkeypatch):
    leftover = Path("/tmp/kr-job-dl.bundle")

    class S3:
        def download_file(self, bucket, key, path):
            Path(path).write_bytes(b"partial")
            raise OSError("connection reset")

    monkeypatch.setenv("KR_DEVELOPER", "dev")
    monkeypatch.setenv("KR_BUCKET", "b")
    monkeypatch.setattr(kr_remote, "s3_client", lambda: S3())
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda *a: tmp_path)
    spec = {"bundle": {"key": "exchange/dev/x.bundle", "ref": "refs/kr/exec"}, "repo": {"slug": "a/b"}}
    monkeypatch.setattr(kr_remote.sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(OSError):
        kr_remote.cmd_import_bundle("job-dl")
    assert not Path("/tmp/kr-job-dl.bundle").exists() and not leftover.exists()


@pytest.mark.parametrize("framed", [False, True])
def test_logs_reject_a_negative_offset(kr_remote, tmp_path, framed):
    job = tmp_path / "jobs" / "job-neg"
    job.mkdir()
    (job / "output.log").write_text("x")
    with pytest.raises(kr_remote.JobError, match="--from"):
        (kr_remote.cmd_logs_framed if framed else kr_remote.cmd_logs)("job-neg", False, -1)


@pytest.mark.skipif(os.name == "nt", reason="kr-remote runs only in the Linux image; this test uses POSIX absolute paths")
def test_fetch_uses_unique_archives_and_index_prefixed_names(kr_remote, tmp_path, monkeypatch, capsys):
    import tarfile

    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "x.txt").write_text(folder)
    uploads = []

    class S3:
        def upload_file(self, path, bucket, key):
            with tarfile.open(path) as tar:
                uploads.append((path, sorted(tar.getnames())))

    monkeypatch.setenv("KR_DEVELOPER", "dev")
    monkeypatch.setenv("KR_BUCKET", "b")
    monkeypatch.setattr(kr_remote, "s3_client", lambda: S3())
    monkeypatch.setattr(kr_remote, "resolve_fetch_path", lambda root, rel: Path(rel))
    paths = [str(tmp_path / "a" / "x.txt"), str(tmp_path / "b" / "x.txt")]
    kr_remote.cmd_fetch("job-f1", "exchange/dev/k", paths)
    kr_remote.cmd_fetch("job-f1", "exchange/dev/k", paths)
    assert uploads[0][1] == ["0-x.txt", "1-x.txt"]
    assert uploads[0][0] != uploads[1][0] and not Path(uploads[0][0]).exists()


def test_fetch_and_workdir_say_when_an_exec_workspace_was_reused_by_a_newer_job(kr_remote, tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _git(tmp_path, "init", "-q", str(workspace))
    for name in ("job-old", "job-new"):
        (tmp_path / "jobs" / name).mkdir()
        (tmp_path / "jobs" / name / "workdir").write_text(str(workspace))
    _run_job(kr_remote, tmp_path, monkeypatch, "job-owner", lambda *a, **k: types.SimpleNamespace(returncode=0),
                   prepare=lambda *a: (workspace, None))
    assert (workspace / ".kr-job").read_text() == "job-owner"
    assert ".kr-job" in _git(workspace, "status", "--porcelain", "--ignored") and \
        _git(workspace, "status", "--porcelain").strip() == ""
    monkeypatch.setenv("KR_DEVELOPER", "dev")
    with pytest.raises(kr_remote.JobError, match="reused by job job-owner"):
        kr_remote.cmd_workdir("job-old")
    with pytest.raises(kr_remote.JobError, match="reused by job job-owner"):
        kr_remote.cmd_fetch("job-old", "exchange/dev/k", ["file.txt"])
    (tmp_path / "jobs" / "job-owner" / "workdir").write_text(str(workspace))
    assert kr_remote.cmd_workdir("job-owner") == 0


def _serve(healthcheck):
    import threading
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), healthcheck.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_healthcheck_ping_ignores_query_string_and_answers_head(healthcheck):
    import http.client

    server = _serve(healthcheck)
    try:
        for method in ("GET", "HEAD"):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request(method, "/ping?x=1")
            assert conn.getresponse().status == 200
            conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        conn.request("GET", "/other")
        assert conn.getresponse().status == 404
    finally:
        server.shutdown()
        server.server_close()
    assert healthcheck.Handler.timeout


def test_healthcheck_decides_status_under_the_lock(healthcheck, monkeypatch):
    held = []
    monkeypatch.setattr(healthcheck, "_job_running", lambda: held.append(healthcheck._lock.locked()) or False)
    healthcheck.current_status()
    assert held == [True]


def test_dockerfile_pins_a_typescript_ts_node_can_use():
    text = (SCRIPT.parent / "Dockerfile").read_text(encoding="utf-8")
    major = int(re.search(r"^ARG TYPESCRIPT_VERSION=(\d+)\.", text, re.MULTILINE).group(1))
    assert major < 7, "TypeScript 7 has no JS API, so ts-node breaks"
    assert "ts-node /tmp/t.ts" in text


def test_the_job_timeout_is_capped_by_the_rest_of_the_session(kr_remote, monkeypatch):
    messages = []
    monkeypatch.setattr(kr_remote, "JOB_TIMEOUT_SECONDS", 27000)
    monkeypatch.setattr(kr_remote, "session_age_seconds", lambda: 5 * 3600)  # 3 h left, minus the 30 min margin
    assert kr_remote.capped_job_timeout(messages.append) == 8 * 3600 - 1800 - 5 * 3600
    assert "session ends" in messages[0]
    monkeypatch.setattr(kr_remote, "JOB_TIMEOUT_SECONDS", 3600)
    monkeypatch.setattr(kr_remote, "session_age_seconds", lambda: 60)
    assert kr_remote.capped_job_timeout() == 3600  # a fresh session keeps the configured limit
    monkeypatch.setattr(kr_remote, "JOB_TIMEOUT_SECONDS", 27000)
    monkeypatch.setattr(kr_remote, "session_age_seconds", lambda: 8 * 3600)
    assert kr_remote.capped_job_timeout() == kr_remote.MIN_JOB_SECONDS
    monkeypatch.setattr(kr_remote, "session_age_seconds", lambda: None)
    assert kr_remote.capped_job_timeout() == 27000


def test_cmd_run_gives_the_capped_timeout_to_the_job(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-cap"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}))
    seen = {}

    def runner(cmd, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(kr_remote, "session_age_seconds", lambda: 7 * 3600)
    monkeypatch.setattr(kr_remote, "prepare", lambda *a: (tmp_path, None))
    _patch_runner(kr_remote, monkeypatch, runner)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir()
    kr_remote.cmd_run("job-cap")
    assert seen["timeout"] == 1800  # 8 h - 30 min margin - 7 h


def test_an_unexpected_error_in_cmd_run_logs_a_traceback(kr_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "job-tb"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "exec", "command": "true", "repo": {"slug": "a/b"}}))

    def boom(*args):
        raise KeyError("x")

    monkeypatch.setattr(kr_remote, "prepare", boom)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.MARKER_DIR.mkdir()
    kr_remote.cmd_run("job-tb")
    log = (job / "output.log").read_text()
    assert (job / "exit_code").read_text() == "2"
    assert "unexpected error: KeyError('x')" in log and "Traceback (most recent call last)" in log and "in boom" in log


def test_session_age_is_none_or_not_negative_from_proc(tmp_path, monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.skip("reads /proc")
    import importlib.machinery
    import importlib.util

    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or _windows_fcntl())
    loader = importlib.machinery.SourceFileLoader("kr_remote_age", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    age = module.session_age_seconds()
    assert age is None or age >= 0
