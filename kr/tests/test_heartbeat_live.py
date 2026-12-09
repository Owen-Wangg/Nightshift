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


# ------------------------------------------------------------------ log-tail-live


def tail_job(mod, monkeypatch, tmp_path, fake, log=None):
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    monkeypatch.setattr(mod, "JOBS_DIR", tmp_path)
    job = "j20261203-225737-7fcd"
    (tmp_path / job).mkdir()
    if log is not None:
        (tmp_path / job / "output.log").write_bytes(log)
    return job


@linux_only
def test_read_log_tail_returns_the_last_bytes_and_the_full_size(monkeypatch, tmp_path):
    mod = load()
    job = tail_job(mod, monkeypatch, tmp_path, FakeS3(), log=b"0123456789")
    assert mod.read_log_tail(job, limit=4) == (b"6789", 10)
    assert mod.read_log_tail(job, limit=100) == (b"0123456789", 10)


@linux_only
def test_read_log_tail_is_none_without_a_log_or_with_a_bad_job_id(monkeypatch, tmp_path):
    mod = load()
    job = tail_job(mod, monkeypatch, tmp_path, FakeS3())
    assert mod.read_log_tail(job) is None and mod.read_log_tail("job1") is None


@linux_only
def test_live_tail_is_put_with_the_log_size_and_only_when_the_log_grew(monkeypatch, tmp_path):
    mod = load()
    fake = FakeS3()
    job = tail_job(mod, monkeypatch, tmp_path, fake, log=b"x" * 10)
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=(job, stop, None, 0.01))
    t.start()
    time.sleep(0.3)
    tails = [p for p in fake.puts if p["Key"].endswith("/log-tail-live")]
    assert len(tails) == 1  # many rounds ran, the log did not change: one put
    assert tails[0]["Key"] == f"agents/users/dev1/jobs/{job}/log-tail-live"
    assert tails[0]["Body"] == b"x" * 10 and tails[0]["Metadata"] == {"log-size": "10"}
    with open(tmp_path / job / "output.log", "ab") as f:
        f.write(b"more")
    time.sleep(0.3)
    stop.set()
    t.join(5)
    tails = [p for p in fake.puts if p["Key"].endswith("/log-tail-live")]
    assert tails[-1]["Metadata"] == {"log-size": "14"} and tails[-1]["Body"] == b"x" * 10 + b"more"
    assert any(p["Key"].endswith("/heartbeat-live") for p in fake.puts)


@linux_only
def test_live_tail_gets_one_last_put_when_the_job_stops(monkeypatch, tmp_path):
    mod = load()
    fake = FakeS3()
    job = tail_job(mod, monkeypatch, tmp_path, fake, log=b"first")
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=(job, stop, None, 30))  # no second round before stop
    t.start()
    time.sleep(0.2)
    with open(tmp_path / job / "output.log", "ab") as f:
        f.write(b" and the end")
    stop.set()
    t.join(5)
    tails = [p for p in fake.puts if p["Key"].endswith("/log-tail-live")]
    assert tails[-1]["Body"] == b"first and the end" and tails[-1]["Metadata"] == {"log-size": "17"}


@linux_only
def test_no_log_means_no_tail_put_and_no_message(monkeypatch, tmp_path):
    mod = load()
    fake = FakeS3()
    job = tail_job(mod, monkeypatch, tmp_path, fake)
    messages = []
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=(job, stop, messages.append, 0.01))
    t.start()
    time.sleep(0.2)
    stop.set()
    t.join(5)
    assert messages == [] and not [p for p in fake.puts if p["Key"].endswith("/log-tail-live")]


@linux_only
def test_a_failed_tail_put_is_logged_once_on_its_own_and_the_heartbeat_goes_on(monkeypatch, tmp_path):
    mod = load()

    class TailFails(FakeS3):
        def put_object(self, **kw):
            if kw["Key"].endswith("/log-tail-live"):
                raise RuntimeError("AccessDenied")
            super().put_object(**kw)

    fake = TailFails()
    job = tail_job(mod, monkeypatch, tmp_path, fake, log=b"abc")
    messages = []
    stop = threading.Event()
    t = threading.Thread(target=mod.heartbeat_live, args=(job, stop, messages.append, 0.01))
    t.start()
    time.sleep(0.3)
    stop.set()
    t.join(5)
    assert len(messages) == 1 and messages[0].startswith("live log tail put failed")
    assert len([p for p in fake.puts if p["Key"].endswith("/heartbeat-live")]) > 3


def test_the_mount_never_writes_the_live_tail_name():
    text = SCRIPT.read_text()
    assert text.count('"/log-tail-live"') == 1 and "log-tail-live" not in text.split("def heartbeat(")[1].split("def heartbeat_live_key")[0]

# ------------------------------------------------------------------ exit_code-live


@linux_only
def test_exit_code_live_is_put_beside_heartbeat_live(monkeypatch):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    job = _unique("jobE")
    assert mod.put_exit_code_live(job, 143) is True
    assert fake.puts == [{"Bucket": "bkt", "Key": f"agents/users/dev1/jobs/{job}/exit_code-live", "Body": b"143"}]
    assert mod.exit_code_live_key(job).rsplit("/", 1)[0] == mod.heartbeat_live_key(job).rsplit("/", 1)[0]


@linux_only
def test_failed_exit_code_put_is_logged_and_never_raises(monkeypatch):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    monkeypatch.setattr(mod, "s3_client", lambda: FakeS3(fail_first=1))
    messages = []
    assert mod.put_exit_code_live(_unique("jobF"), 0, messages.append) is False
    assert len(messages) == 1 and messages[0].startswith("live exit code put failed")


@linux_only
def test_exit_code_live_is_put_after_the_mount_write_and_never_by_the_heartbeat():
    text = SCRIPT.read_text()
    assert text.count('"/exit_code-live"') == 1
    assert "exit_code-live" not in text.split("def heartbeat(")[1].split("def heartbeat_live_key")[0]
    assert text.index("write_exit_code(d, job_id, code, log)\n") < text.index("put_exit_code_live(job_id, code, late_log)")


def test_read_exit_code_prefers_live_and_falls_back():
    from kiro_remote.aws import read_exit_code

    store = {"p/exit_code-live": ("143\n", 5.0), "p/exit_code": ("0", 9.0)}

    def get(key):
        return store.get(key, (None, None))

    assert read_exit_code(get, "p/") == ("143", 5.0)
    del store["p/exit_code-live"]
    assert read_exit_code(get, "p/") == ("0", 9.0)  # older runtime
    store["p/exit_code-live"] = ("  ", 7.0)
    assert read_exit_code(get, "p/") == ("0", 9.0)
    assert read_exit_code(lambda key: (None, None), "p/") == ("", None)


# ------------------------------------------------------------------ output-final.log


@linux_only
def test_output_final_is_put_beside_exit_code_live(monkeypatch, tmp_path):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    monkeypatch.setattr(mod, "job_dir", lambda job_id: tmp_path)
    (tmp_path / "output.log").write_bytes(b"line\n[kr] finished with exit code 0\n")
    job = _unique("jobG")
    assert mod.put_output_final_live(job) is True
    put = fake.puts[0]
    assert put["Key"] == f"agents/users/dev1/jobs/{job}/output-final.log"
    assert put["Body"] == b"line\n[kr] finished with exit code 0\n"
    assert mod.output_final_live_key(job).rsplit("/", 1)[0] == mod.exit_code_live_key(job).rsplit("/", 1)[0]


@linux_only
def test_output_final_is_capped_and_failure_never_raises(monkeypatch, tmp_path):
    mod = load()
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    monkeypatch.setattr(mod, "OUTPUT_FINAL_MAX_BYTES", 10)
    monkeypatch.setattr(mod, "job_dir", lambda job_id: tmp_path)
    (tmp_path / "output.log").write_bytes(b"x" * 25)
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    assert mod.put_output_final_live(_unique("jobH")) is True and fake.puts[0]["Body"] == b"x" * 10
    messages = []
    monkeypatch.setattr(mod, "s3_client", lambda: FakeS3(fail_first=1))
    assert mod.put_output_final_live(_unique("jobI"), messages.append) is False
    assert messages[0].startswith("live final log put failed")


@linux_only
def test_finished_line_is_logged_before_the_final_tail_and_exit_code():
    text = SCRIPT.read_text()
    run = text.split("def cmd_run(")[1]
    finished = run.index('log(f"finished with exit code {code}")')
    assert finished < run.index("stop.set()") < run.index("write_exit_code(d, job_id, code, log)")
    assert run.index("write_exit_code(d, job_id, code, log)") < run.index("put_output_final_live(job_id, late_log)") < run.index("put_exit_code_live(job_id, code, late_log)")
