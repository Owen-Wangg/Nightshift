"""heartbeat-live: S3 liveness that does not wait for the mount, readers' fallback, and the end-of-job sweep."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kiro_remote.aws import read_beat

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


def load():
    loader = importlib.machinery.SourceFileLoader("kr_remote_hb", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_hb", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class FakeS3:
    def __init__(self, fail_first=0):
        self.puts = []
        self.fail = fail_first

    def put_object(self, **kw):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("AccessDenied")
        self.puts.append(kw)


@linux_only
def test_live_heartbeat_key_and_body(monkeypatch):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=("job1", stop, None, 0.01))
    t.start()
    time.sleep(0.2)
    stop.set()
    t.join(5)
    assert fake.puts and fake.puts[0]["Bucket"] == "bkt"
    assert fake.puts[0]["Key"] == "agents/users/dev1/jobs/job1/heartbeat-live"
    assert abs(int(fake.puts[0]["Body"]) - time.time()) < 5


@linux_only
def test_failed_put_is_logged_once_and_retried(monkeypatch):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    fake = FakeS3(fail_first=3)
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    messages = []
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=("job1", stop, messages.append, 0.01))
    t.start()
    time.sleep(0.3)
    stop.set()
    t.join(5)
    assert len(messages) == 1
    assert fake.puts  # kept trying


def test_mount_heartbeat_does_not_write_live_name():
    assert "heartbeat-live" not in SCRIPT.read_text().split("def heartbeat(")[1].split("def heartbeat_live_key")[0]


def test_read_beat_prefers_live_and_falls_back():
    store = {"p/heartbeat-live": "200\n", "p/heartbeat": "100"}
    assert read_beat(store.get, "p/") == 200
    del store["p/heartbeat-live"]
    assert read_beat(store.get, "p/") == 100
    store["p/heartbeat-live"] = "junk"
    assert read_beat(store.get, "p/") == 100
    assert read_beat({}.get, "p/") is None


def test_status_uses_live_heartbeat():
    from kiro_remote import commands

    now = int(time.time())
    store = {"p/heartbeat-live": str(now), "p/heartbeat": str(now - 5000)}
    assert read_beat(store.get, "p/") == now
    assert commands.HEARTBEAT_STALE_SECONDS < 5000


def test_terminated_sets_code_before_logging():
    src = SCRIPT.read_text()
    block = src.split("except Terminated as error:\n            code")[1].split("\n")[0]
    assert "128 + error.signum" in block


def _unique(prefix):
    return f"{prefix}{secrets.token_hex(4)}"


@linux_only
def test_sweep_kills_escaped_marked_process_only():
    mod = load()
    job = _unique("jobA")  # unique: a concurrent test run's sweep must not see our marker
    marked_env = dict(os.environ, KR_JOB_ID=job)
    other_env = dict(os.environ, KR_JOB_ID=job + "B")
    escaped = subprocess.Popen(["sleep", "60"], env=marked_env, start_new_session=True)
    other_job = subprocess.Popen(["sleep", "60"], env=other_env, start_new_session=True)
    plain = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        assert mod.sweep_job_processes(job, 999999, grace=1) >= 1
        assert escaped.wait(5) == -signal.SIGTERM
        assert other_job.poll() is None
        assert plain.poll() is None
    finally:
        for p in (escaped, other_job, plain):
            p.kill()
            p.wait()


@linux_only
def test_sweep_finds_env_i_escapee_by_session():
    mod = load()
    leader = subprocess.Popen(["env", "-i", "sleep", "60"], start_new_session=True)
    try:
        time.sleep(0.2)
        mod.sweep_job_processes(_unique("jobZ"), leader.pid, grace=1)
        assert leader.wait(5) == -signal.SIGTERM
    finally:
        leader.kill()
        leader.wait()


@linux_only
def test_run_job_process_sweeps_setsid_daemon(tmp_path):
    mod = load()
    pidfile = tmp_path / "pid"
    cmd = ["bash", "-c", f"setsid sleep 60 & echo $! > {pidfile}; sleep 0.3"]
    job = _unique("jobS")
    code = mod.run_job_process(cmd, 30, job_id=job, env=dict(os.environ, KR_JOB_ID=job))
    assert code == 0
    pid = int(pidfile.read_text())
    time.sleep(0.3)
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        state = "gone"
    assert state in ("gone", "Z")
