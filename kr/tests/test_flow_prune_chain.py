"""Pruning a resume chain removes the shared worktree once no job folder names it."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "kiro", "kr-remote")


def _load():
    loader = importlib.machinery.SourceFileLoader("kr_remote_chain", SCRIPT)
    spec = importlib.util.spec_from_loader("kr_remote_chain", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_prune_removes_shared_worktree_after_whole_chain(tmp_path, monkeypatch):
    rem = _load()
    jobs, work = tmp_path / "jobs", tmp_path / "work"
    monkeypatch.setattr(rem, "JOBS_DIR", jobs)
    monkeypatch.setattr(rem, "WORK_ROOT", work)
    monkeypatch.setattr(rem, "cache_path", lambda slug: tmp_path)
    monkeypatch.setattr(rem, "git", lambda *a, **k: None)
    monkeypatch.setattr(rem, "job_state", lambda job_id: "done")
    shared = work / "jfirst"
    shared.mkdir(parents=True)
    old = time.time() - 365 * 86400
    for name in ("jfirst", "jresume"):
        folder = jobs / name
        folder.mkdir(parents=True)
        (folder / "workdir").write_text(str(shared))
        (folder / "exit_code").write_text("0")
        (folder / "spec.json").write_text(json.dumps({"repo": {"slug": "a/b"}}))
    os.utime(str(jobs / "jfirst"), (old, old))
    rem.prune_old_jobs()
    assert shared.is_dir()  # the resume job is still unpruned and names it
    assert (jobs / "jresume").is_dir()
    os.utime(str(jobs / "jresume"), (old, old))
    rem.prune_old_jobs()
    assert not (jobs / "jresume").exists()
    assert not shared.exists()
