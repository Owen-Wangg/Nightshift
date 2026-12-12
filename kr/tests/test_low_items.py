"""Finished-job worktree cleanup in kr-remote, and `stopped` for jobs quiet past any session lifetime."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import time

import pytest
from conftest import unique_job_id
from test_commands import BASE, JOB, FakeS3

from kiro_remote import commands as c
from kiro_remote.config import SESSION_MAX_SECONDS

# Unique per process: kr-remote sweeps processes by KR_JOB_ID, so a fixed id could kill another run's job.
JOB_1 = unique_job_id()
JOB_2 = unique_job_id()
JOB_3 = unique_job_id()
JOB_4 = unique_job_id()
JOB_5 = unique_job_id()
JOB_6 = unique_job_id(3 * 3600)  # the resume sorts after the first job
JOB_7 = unique_job_id(5 * 3600)


SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "kiro", "kr-remote")
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")


def _load():
    loader = importlib.machinery.SourceFileLoader("kr_remote_low", SCRIPT)
    spec = importlib.util.spec_from_loader("kr_remote_low", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def rem(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(mod, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(mod, "cache_path", lambda slug: tmp_path)
    mod.calls = []
    monkeypatch.setattr(mod, "git", lambda *a, **k: mod.calls.append(a))
    (tmp_path / "work").mkdir()
    return mod


def _job(rem, name, workdir, *, ended_ago=None, result=True, spec=None):
    folder = rem.JOBS_DIR / name
    folder.mkdir(parents=True)
    (folder / "workdir").write_text(str(workdir))
    (folder / "spec.json").write_text(json.dumps(spec or {"mode": "run", "repo": {"slug": "a/b"}}))
    if ended_ago is not None:
        (folder / "exit_code").write_text("0")
        old = time.time() - ended_ago
        os.utime(str(folder / "exit_code"), (old, old))
    if result:
        (folder / "result.json").write_text("{}")
    return folder


def _worktree(rem, name):
    path = rem.WORK_ROOT / name
    path.mkdir()
    return path


@linux_only
def test_old_finished_worktree_is_removed(rem):
    tree = _worktree(rem, JOB_1)
    _job(rem, tree.name, tree, ended_ago=3 * 3600)
    rem.prune_finished_worktrees()
    assert not tree.exists()
    assert ("worktree", "remove", "--force", str(tree)) in rem.calls


@linux_only
def test_recent_running_or_unsaved_worktrees_are_kept(rem):
    recent = _worktree(rem, JOB_1)
    _job(rem, recent.name, recent, ended_ago=600)
    running = _worktree(rem, JOB_2)
    _job(rem, running.name, running)
    unsaved = _worktree(rem, JOB_3)
    _job(rem, unsaved.name, unsaved, ended_ago=3 * 3600, result=False)
    orphan = _worktree(rem, JOB_4)  # no job folder names it
    shared = _worktree(rem, "exec-a__b")
    _job(rem, JOB_5, shared, ended_ago=3 * 3600)
    rem.prune_finished_worktrees()
    assert all(p.is_dir() for p in (recent, running, unsaved, orphan, shared))


@linux_only
def test_a_resume_chain_keeps_the_worktree_until_every_job_is_old(rem):
    tree = _worktree(rem, JOB_1)
    _job(rem, tree.name, tree, ended_ago=5 * 3600)
    _job(rem, JOB_6, tree, ended_ago=600)  # the resume ended recently
    rem.prune_finished_worktrees()
    assert tree.is_dir()
    os.utime(str(rem.JOBS_DIR / JOB_6 / "exit_code"), (0, 0))
    rem.prune_finished_worktrees()
    assert not tree.exists()


@linux_only
def test_a_starting_resume_keeps_its_worktree(rem):
    tree = _worktree(rem, JOB_1)
    _job(rem, tree.name, tree, ended_ago=5 * 3600)
    folder = rem.JOBS_DIR / JOB_7  # placed, no workdir file yet
    folder.mkdir()
    (folder / "spec.json").write_text(json.dumps({"mode": "resume", "resume_job": tree.name}))
    rem.prune_finished_worktrees()
    assert tree.is_dir()


@linux_only
def test_a_held_resume_lock_keeps_the_worktree(rem):
    import fcntl

    tree = _worktree(rem, JOB_1)
    _job(rem, tree.name, tree, ended_ago=5 * 3600)
    with open(str(rem.WORK_ROOT / f".resume-{tree.name}.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rem.prune_finished_worktrees()
    assert tree.is_dir()


@linux_only
def test_cleanup_never_raises(rem, monkeypatch):
    monkeypatch.setattr(rem, "WORK_ROOT", rem.WORK_ROOT / "missing")
    rem.prune_finished_worktrees()


def _spec():
    return json.dumps({"mode": "run", "prompt": "p", "repo": {"slug": "o/r"}})


def test_a_job_quiet_past_any_session_lifetime_is_stopped():
    now = 2_000_000_000.0
    old = int(now - SESSION_MAX_SECONDS - 3600)
    s3 = FakeS3({f"{BASE}{JOB}/spec.json": _spec(), f"{BASE}{JOB}/heartbeat": str(old)})
    assert c._job_from_s3(s3, "b", f"{BASE}{JOB}/", now)["state"] == "stopped"


def test_a_job_with_a_recent_old_heartbeat_stays_stale():
    now = 2_000_000_000.0
    s3 = FakeS3({f"{BASE}{JOB}/spec.json": _spec(), f"{BASE}{JOB}/heartbeat": str(int(now - 3600))})
    assert c._job_from_s3(s3, "b", f"{BASE}{JOB}/", now)["state"] == "stale"


def test_a_job_with_no_heartbeat_uses_its_start_time():
    now = 2_000_000_000.0
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - SESSION_MAX_SECONDS - 3600))
    s3 = FakeS3({f"{BASE}{JOB}/spec.json": _spec(), f"{BASE}{JOB}/started_at": started})
    assert c._job_from_s3(s3, "b", f"{BASE}{JOB}/", now)["state"] == "stopped"
    s3 = FakeS3({f"{BASE}{JOB}/spec.json": _spec(), f"{BASE}{JOB}/started_at": "garbage"})
    assert c._job_from_s3(s3, "b", f"{BASE}{JOB}/", now)["state"] == "stale"
