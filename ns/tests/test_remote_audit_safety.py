"""ns-remote audit: no safety branch when nothing needs saving; a duplicate start keeps the local exit code."""

from __future__ import annotations

import sys

import pytest
from test_durable_results import _job, _remote_heads, _repo, load_ns_remote  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="ns-remote runs only on the Linux microVM (fcntl)")


def test_only_skipped_untracked_files_make_no_safety_branch(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    before = _remote_heads(fork)

    # The workspace is dirty to `git status`, but everything new is a secret or a dependency folder.
    def agent(w):
        (w / ".env").write_text("TOKEN=x\n")
        (w / "node_modules").mkdir()
        (w / "node_modules" / "m.js").write_text("x")

    _, code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-sk", work, agent)
    assert code == "0"
    assert result["status"] == "clean"
    assert {s["path"] for s in result["skipped"]} == {".env", "node_modules/m.js"}
    assert _remote_heads(fork) == before  # no agent/safety-* branch pointing at the old commit
    assert "work preserved" not in log


def test_a_duplicate_start_keeps_the_local_exit_code(ns_remote, tmp_path, monkeypatch):
    fallback = tmp_path / "exit" / "job-dup"
    monkeypatch.setattr(ns_remote, "exit_fallback_file", lambda job_id: tmp_path / "exit" / job_id)
    fallback.parent.mkdir()
    fallback.write_text("3")
    (ns_remote.JOBS_DIR / "job-dup").mkdir()
    with pytest.raises(ns_remote.JobError, match="already exists"):
        ns_remote.start_job("job-dup", {"mode": "exec", "command": "true"})
    assert fallback.read_text() == "3"
