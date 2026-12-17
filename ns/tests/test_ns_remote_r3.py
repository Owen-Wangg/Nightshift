"""ns-remote r3: live puts for spec/started_at/result, xdist worker cap, parallel doctor, numbered exec slots."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import threading
import types
import typing
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "ns-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote runs on the Linux VM")


def load():
    name = "ns_remote_r3_" + secrets.token_hex(4)
    loader = importlib.machinery.SourceFileLoader(name, str(SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class FakeS3:
    def __init__(self, fail=False):
        self.puts = []
        self.fail = fail

    def put_object(self, **kw):
        if self.fail:
            raise RuntimeError("AccessDenied")
        self.puts.append(kw)


@pytest.fixture
def s3(monkeypatch):
    mod = load()
    monkeypatch.setenv("NS_DEVELOPER", "dev1")
    monkeypatch.setenv("NS_BUCKET", "bkt")
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    return mod, fake


# ---------------------------------------------------------------- spec-live, started_at-live, result-live


@linux_only
def test_start_puts_spec_and_started_at_live(s3, tmp_path):
    mod, fake = s3
    (tmp_path / "spec.json").write_text('{"mode": "exec", "prompt": "x"}', encoding="utf-8")
    (tmp_path / "started_at").write_text("2026-12-12T00:00:00Z", encoding="utf-8")
    mod.put_start_live("job-r3-a", tmp_path)
    puts = {p["Key"]: p["Body"] for p in fake.puts}
    assert puts == {"agents/users/dev1/jobs/job-r3-a/spec-live": b'{"mode": "exec", "prompt": "x"}',
                    "agents/users/dev1/jobs/job-r3-a/started_at-live": b"2026-12-12T00:00:00Z"}


@linux_only
def test_start_put_scrubs_secrets_in_the_spec(s3, tmp_path):
    mod, fake = s3
    token = "ghp_" + "a" * 36
    (tmp_path / "spec.json").write_text(json.dumps({"prompt": f"use {token}"}), encoding="utf-8")
    mod.put_start_live("job-r3-b", tmp_path)
    assert token.encode() not in fake.puts[0]["Body"] and b"[redacted]" in fake.puts[0]["Body"]


@linux_only
def test_live_puts_are_best_effort(monkeypatch, tmp_path):
    mod = load()
    monkeypatch.setenv("NS_DEVELOPER", "dev1")
    monkeypatch.setenv("NS_BUCKET", "bkt")
    monkeypatch.setattr(mod, "s3_client", lambda: FakeS3(fail=True))
    (tmp_path / "spec.json").write_text("{}", encoding="utf-8")
    (tmp_path / "result.json").write_text("{}", encoding="utf-8")
    messages: list = []
    mod.put_start_live("job-r3-c", tmp_path, messages.append)  # must not raise
    assert mod.put_result_live("job-r3-c", tmp_path, messages.append) is False
    assert any("spec-live put failed" in m for m in messages) and any("result put failed" in m for m in messages)


@linux_only
def test_live_puts_skip_without_bucket_or_file(monkeypatch, tmp_path):
    mod = load()
    monkeypatch.delenv("NS_BUCKET", raising=False)
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    (tmp_path / "spec.json").write_text("{}", encoding="utf-8")
    mod.put_start_live("job-r3-d", tmp_path)
    assert mod.put_result_live("job-r3-d", tmp_path) is False  # no result.json, no bucket
    monkeypatch.setenv("NS_BUCKET", "bkt")
    monkeypatch.setenv("NS_DEVELOPER", "dev1")
    assert mod.put_result_live("job-r3-d", tmp_path) is False  # bucket but no result.json
    assert fake.puts == []


@linux_only
def test_result_live_puts_the_result_file(s3, tmp_path):
    mod, fake = s3
    (tmp_path / "result.json").write_text('{"status": "clean"}', encoding="utf-8")
    assert mod.put_result_live("job-r3-e", tmp_path) is True
    assert fake.puts[0]["Key"] == "agents/users/dev1/jobs/job-r3-e/result-live"
    assert fake.puts[0]["Body"] == b'{"status": "clean"}'


@linux_only
def test_run_order_result_live_after_final_phase_update_before_exit_code_live():
    text = SCRIPT.read_text(encoding="utf-8")
    run = text[text.index("def cmd_run("):text.index("# ------------------------------------------------------------------ logs / status")]
    assert run.index("finish_phases(d, late_log)") < run.index("put_result_live(job_id, d, late_log)") \
        < run.index("put_exit_code_live(job_id, code, late_log)")
    assert "target=put_start_live" in run  # on a thread: the S3 call never delays the job


# ---------------------------------------------------------------- xdist workers


@linux_only
@pytest.mark.parametrize("cpus,jobs,expected", [(8, 1, 8), (8, 2, 4), (8, 3, 3), (8, 8, 2), (2, 5, 2), (1, 1, 2), (8, 0, 8)])
def test_xdist_workers_share_cpus(cpus, jobs, expected):
    assert load().xdist_workers(cpus, jobs) == expected


@linux_only
def test_running_jobs_counts_fresh_markers_only(tmp_path):
    mod = load()
    assert mod.running_jobs(tmp_path / "missing") == 1
    assert mod.running_jobs(tmp_path) == 1  # at least the caller
    for name in ("a", "b", "c"):
        (tmp_path / name).touch()
    old = tmp_path / "stale"
    old.touch()
    os.utime(old, (1000, 1000))
    assert mod.running_jobs(tmp_path) == 3  # the stale marker of a crashed job is not counted


@linux_only
def test_job_env_exports_xdist_workers_unless_set():
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'if "PYTEST_XDIST_AUTO_NUM_WORKERS" not in env:' in text
    assert 'env["PYTEST_XDIST_AUTO_NUM_WORKERS"] = str(xdist_workers())' in text


# ---------------------------------------------------------------- parallel doctor


class _Response:
    headers: typing.ClassVar[dict] = {"github-authentication-token-expiration": "soon"}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return b'{"login": "octo"}'


def _install_fake_aws(monkeypatch, calls, vault_fails=False):
    class Client:
        def get_workload_access_token(self, **kw):
            calls.append("token")
            if vault_fails:
                raise PermissionError("denied: secret detail")
            return {"workloadAccessToken": "wat"}

        def get_resource_api_key(self, **kw):
            calls.append(kw["resourceCredentialProviderName"])
            return {"apiKey": "k-" + kw["resourceCredentialProviderName"]}

    boto3 = types.ModuleType("boto3")
    boto3.client = lambda *a, **kw: Client()
    config = types.ModuleType("botocore.config")
    config.Config = lambda **kw: kw
    botocore = types.ModuleType("botocore")
    botocore.config = config
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", config)


@linux_only
def test_doctor_runs_checks_in_parallel_with_one_workload_token(monkeypatch, capsys):
    mod = load()
    calls: list = []
    _install_fake_aws(monkeypatch, calls)
    monkeypatch.setattr(mod, "load_runtime_env", lambda: None)
    monkeypatch.delenv("AGENTCORE_CREDENTIAL_PROVIDER", raising=False)
    monkeypatch.delenv("AGENTCORE_GITHUB_CREDENTIAL", raising=False)
    # Three slow checks meet at a barrier: run one after another, the barrier would break and the check would error.
    barrier = threading.Barrier(3, timeout=10)

    def slow_version(cmd):
        barrier.wait()
        return cmd[0] + " 1.0"

    def slow_claude():
        barrier.wait()
        return {"claude_profile": "p", "claude_version": "2.0", "claude_access": True}

    monkeypatch.setattr(mod, "doctor_version", slow_version)
    monkeypatch.setattr(mod, "claude_doctor_report", slow_claude)
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: _Response())
    assert mod.cmd_doctor() == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"ok", "kiro_cli", "node", "cpus", "memory_gb", "storage_mounted", "developer", "claude_profile",
                           "claude_version", "claude_access", "kiro_key", "github_token", "github_login",
                           "github_token_expires"}
    assert report["kiro_cli"] == "kiro-cli 1.0" and report["node"] == "node 1.0"
    assert report["kiro_key"] is True and report["github_token"] is True and report["github_login"] == "octo"
    assert calls.count("token") == 1  # one workload token for both Token Vault checks
    assert sorted(c for c in calls if c != "token") == ["github-pat", "kiro-api-key"]
    assert "k-github-pat" not in json.dumps(report)


@linux_only
def test_doctor_vault_failure_reports_both_without_secrets(monkeypatch, capsys):
    mod = load()
    calls: list = []
    _install_fake_aws(monkeypatch, calls, vault_fails=True)
    monkeypatch.setattr(mod, "load_runtime_env", lambda: None)
    monkeypatch.setattr(mod, "doctor_version", lambda cmd: "v")
    monkeypatch.setattr(mod, "claude_doctor_report", lambda: {"claude_profile": "p"})
    assert mod.cmd_doctor() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["kiro_key"] is False and report["kiro_key_error"] == "PermissionError"
    assert report["github_token"] is False and report["github_token_error"] == "Token Vault lookup failed: PermissionError"
    assert "secret detail" not in json.dumps(report)
    assert calls == ["token"]  # the failing call is not repeated


@linux_only
def test_doctor_version_reports_errors_as_text(monkeypatch):
    mod = load()

    def boom(*a, **kw):
        raise subprocess.TimeoutExpired("x", 20)

    monkeypatch.setattr(mod.subprocess, "run", boom)
    assert mod.doctor_version(["x"]).startswith("error: ")


# ---------------------------------------------------------------- exec slots


def _prepare_env(mod, monkeypatch, tmp_path):
    work = tmp_path / "work"
    monkeypatch.setattr(mod, "WORK_ROOT", work)
    monkeypatch.setattr(mod, "cache_path", lambda slug: tmp_path / "cache")
    monkeypatch.setattr(mod, "git", lambda *a, **kw: subprocess.CompletedProcess(a, 0, "abc123\n", ""))
    made: list = []

    def add_worktree(cache, path, commit):
        (path / ".git").mkdir(parents=True)
        made.append(path.name)

    monkeypatch.setattr(mod, "add_worktree", add_worktree)
    return work, made


@linux_only
def test_exec_slot_names_do_not_collide_with_other_repositories():
    mod = load()
    assert mod.exec_slot_name("exec-o__r", 0) == "exec-o__r"  # slot 0 keeps the old folder: warm caches survive
    assert mod.exec_slot_name("exec-o__r", 3) == "exec-o__r~3"
    assert mod.exec_slot_name("exec-o__r", 1) != "exec-o__r-1"  # the workspace of a repository named `r-1`


@linux_only
def test_exec_jobs_take_the_next_free_slot_not_a_cold_directory(monkeypatch, tmp_path):
    mod = load()
    work, _made = _prepare_env(mod, monkeypatch, tmp_path)
    spec = {"mode": "exec", "repo": {"slug": "o/r"}}
    messages: list = []
    held = []
    try:
        for expected in ("exec-o__r", "exec-o__r~1", "exec-o__r~2"):
            workdir, lock = mod.prepare("job-r3-x", spec, messages.append)
            held.append(lock)
            assert workdir == work / expected and lock is not None
        assert any("warm workspace exec-o__r~1" in m for m in messages)
        held[0].close()  # slot 0 is free again: the next job gets the warmest workspace back
        workdir, lock = mod.prepare("job-r3-x", spec, messages.append)
        held.append(lock)
        assert workdir == work / "exec-o__r"
    finally:
        for lock in held:
            lock.close()


@linux_only
def test_exec_falls_back_to_a_fresh_directory_when_all_slots_are_busy(monkeypatch, tmp_path):
    import fcntl

    mod = load()
    work, _made = _prepare_env(mod, monkeypatch, tmp_path)
    work.mkdir()
    handles = []
    try:
        for number in range(mod.EXEC_SLOTS):
            handle = open(str(work / mod.exec_slot_name("exec-o__r", number)) + ".lock", "w", encoding="utf-8")  # noqa: SIM115 - held until the finally block
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            handles.append(handle)
        messages: list = []
        workdir, lock = mod.prepare("job-r3-y", {"mode": "exec", "repo": {"slug": "o/r"}}, messages.append)
        assert workdir == work / "job-r3-y" and lock is None
        assert any("shared workspaces are in use" in m for m in messages)
    finally:
        for handle in handles:
            handle.close()
