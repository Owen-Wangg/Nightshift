"""ns-remote: spec validation, resume of a running job, partial state saves, status and timeout text."""

from __future__ import annotations

import json
import os
import signal
import sys
import time

import pytest
import test_runtime
from test_durable_results import _kiro

ns_remote = test_runtime.ns_remote  # the fixture that loads the script

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="ns-remote runs only on the Linux microVM (fcntl)")


def test_end_of_job_git_keeps_its_own_short_timeout(ns_remote):
    assert ns_remote.GIT_TIMEOUT_SECONDS == 60
    assert ns_remote.GIT_PREP_TIMEOUT_SECONDS == 300


@pytest.mark.parametrize("seconds, text", [(1800, "30 minutes"), (3600, "1 hour"), (3660, "1 hour 1 minute"), (30, "30 seconds")])
def test_timeout_text(ns_remote, seconds, text):
    assert ns_remote.timeout_text(seconds) == text


@pytest.mark.parametrize("spec", [
    {"mode": "run", "prompt": "p"},
    {"mode": "run", "prompt": "p", "repo": {"slug": "bad slug"}},
    {"mode": "run", "repo": {"slug": "a/b"}},
    {"mode": "exec", "repo": {"slug": "a/b"}},
    {"mode": "exec", "command": "true", "repo": "a/b"},
    {"mode": "resume", "prompt": "p"},
    {"mode": "resume", "prompt": "p", "resume_job": "../x"},
])
def test_start_rejects_a_spec_that_would_fail_later(ns_remote, spec):
    with pytest.raises(ns_remote.JobError):
        ns_remote.start_job("job-bad", spec)
    assert not (ns_remote.JOBS_DIR / "job-bad").exists()


def test_resume_of_a_running_job_is_rejected(ns_remote, tmp_path):
    old = tmp_path / "jobs" / "job-old"
    old.mkdir()
    (old / "heartbeat").write_text(str(int(time.time())))
    with pytest.raises(ns_remote.JobError, match="still running") as raised:
        ns_remote.prepare("job-new", {"mode": "resume", "resume_job": "job-old"}, lambda m: None)
    assert raised.value.reason == "job-running"


def test_a_size_limited_save_is_not_marked_complete(ns_remote, tmp_path, monkeypatch):
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions").mkdir()
    (kiro / "sessions" / "a.json").write_text("12345")
    (kiro / "sessions" / "b.json").write_text("12345")
    job = tmp_path / "out"
    job.mkdir()
    monkeypatch.setattr(ns_remote, "STATE_MAX_BYTES", 7)
    assert ns_remote.save_kiro_state(job, time.time() - 10, lambda m: None) == 1
    assert not (job / "kiro-state" / "state-complete").exists()


def test_status_skips_specs_that_are_not_objects(ns_remote, tmp_path, capsys):
    for name, text in (("job-a", "[1]"), ("job-b", json.dumps({"mode": "exec", "repo": "x", "command": "ls"}))):
        d = tmp_path / "jobs" / name
        d.mkdir()
        (d / "spec.json").write_text(text)
        (d / "started_at").write_text("2026-01-01T00:00:00Z")
    assert ns_remote.cmd_status() == 0
    jobs = json.loads(capsys.readouterr().out)
    assert [j["id"] for j in jobs] == ["job-b"] and jobs[0]["repo"] is None


def test_a_missing_spec_still_writes_exit_code(ns_remote, tmp_path):
    d = tmp_path / "jobs" / "job-nospec"
    d.mkdir()
    assert ns_remote.cmd_run("job-nospec") == 0
    assert (d / "exit_code").read_text() == "2"
    assert "spec.json" in (d / "output.log").read_text()


def test_a_stale_exit_fallback_is_removed_when_the_id_is_reused(ns_remote, tmp_path, monkeypatch):
    fallback = ns_remote.exit_fallback_file("job-r")
    fallback.parent.mkdir(parents=True, exist_ok=True)
    fallback.write_text("7")
    monkeypatch.setattr(ns_remote.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0, "stderr": ""})())
    ns_remote.start_job("job-r", {"mode": "exec", "command": "true", "repo": {"slug": "a/b"}})
    assert not fallback.exists()
    assert ns_remote.job_state("job-r") == "running"


def test_sigint_is_turned_into_a_clean_exit_code(ns_remote):
    handler_calls = []
    real = signal.signal
    try:
        signal.signal = lambda n, h: handler_calls.append(n)
        # cmd_run installs handlers first thing; a missing spec ends it right after.
        d = ns_remote.job_dir("job-sig")
        d.mkdir(parents=True)
        ns_remote.cmd_run("job-sig")
    finally:
        signal.signal = real
    assert signal.SIGINT in handler_calls
    assert os.path.exists(d / "exit_code")


@pytest.mark.parametrize("field, url", [
    ("upstream", "--upload-pack=touch /tmp/pwned"),
    ("upstream", "ext::sh -c id"),
    ("fork", "file:///etc"),
    ("fork", "http://github.com/a/b.git"),
    ("upstream", "https://evil.example/a/b.git"),
])
def test_spec_rejects_repository_urls_that_are_not_github_https(ns_remote, field, url):
    spec = {"mode": "run", "prompt": "p", "repo": {"slug": "a/b", "upstream": "https://github.com/a/b.git", field: url}}
    with pytest.raises(ns_remote.JobError, match=field):
        ns_remote.validate_spec(spec)


def test_spec_accepts_github_https_repository_urls(ns_remote):
    ns_remote.validate_spec({"mode": "run", "prompt": "p", "repo": {
        "slug": "a/b", "upstream": "https://github.com/a/b.git", "fork": "https://github.com/me/b.git"}})


def test_import_bundle_rejects_remote_urls_that_could_be_git_options(ns_remote, tmp_path, monkeypatch):
    import io
    monkeypatch.setenv("NS_DEVELOPER", "dev")
    monkeypatch.setattr(ns_remote, "JOBS_DIR", tmp_path / "jobs")
    called = []
    monkeypatch.setattr(ns_remote, "ensure_cache", lambda *a: called.append(a) or tmp_path)
    spec = {"bundle": {"key": "exchange/dev/x.bundle", "ref": "refs/ns/exec"},
            "repo": {"slug": "a/b", "remotes": ["--upload-pack=touch /tmp/pwned"]}}
    monkeypatch.setattr(ns_remote.sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(ns_remote.JobError, match="remote URLs"):
        ns_remote.cmd_import_bundle("job-opt")
    assert not called
