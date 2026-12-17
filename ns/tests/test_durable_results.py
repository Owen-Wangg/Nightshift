"""Durable results: the safety branch and result.json at the end of a job, and conversation state for ns resume."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import time
import types

import pytest
from test_runtime import SCRIPT, _git, _patch_runner, _run_job

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="ns-remote runs only on the Linux microVM (fcntl)")

REAL_RUN = subprocess.run


@pytest.fixture(name="ns_remote")
def load_ns_remote(tmp_path, monkeypatch):
    """kiro/ns-remote as a module, with the jobs and work folders in tmp_path (as in test_runtime.py)."""
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    monkeypatch.setenv("NS_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("NS_WORK_ROOT", str(tmp_path / "work"))
    loader = importlib.machinery.SourceFileLoader("ns_remote_durable", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    module.MARKER_DIR = tmp_path / "markers"
    monkeypatch.setattr(module, "load_runtime_env", lambda: None)
    monkeypatch.setattr(module.signal, "SIGHUP", 1, raising=False)
    (tmp_path / "jobs").mkdir()
    return module


def _repo(tmp_path):
    """A bare 'fork', and a clone with one commit whose origin is that fork."""
    fork, work = tmp_path / "fork.git", tmp_path / "repo"
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(fork))
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    (work / "a.txt").write_text("one\n")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-q", "-m", "start")
    _git(work, "remote", "add", "origin", str(fork))
    _git(work, "push", "-q", "origin", "main")
    return fork, work


def _job(ns_remote, tmp_path, monkeypatch, job_id, work, agent, mode="run", runner=None):
    """Run a job whose fake agent is `agent(work)`; returns (job folder, exit code, log, result.json or None)."""
    def run(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        agent(work)
        return types.SimpleNamespace(returncode=0)

    spec = {"mode": mode, "prompt": "p", "_context": "c", "repo": {"slug": "a/b"}}
    if mode == "resume":
        spec["resume_job"] = "job-prev"
    if mode == "exec":
        spec["command"] = "true"
    monkeypatch.setattr(ns_remote.subprocess, "run", REAL_RUN)
    job = _run_job(ns_remote, tmp_path, monkeypatch, job_id, runner or run, spec, prepare=lambda *a: (work, None))
    result_file = job / "result.json"
    result = json.loads(result_file.read_text()) if result_file.exists() else None
    return job, (job / "exit_code").read_text(), (job / "output.log").read_text(), result


def _remote_heads(fork):
    out = _git(fork, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/")
    return dict(line.split() for line in out.splitlines())


def test_uncommitted_changes_go_to_a_wip_branch_and_the_agents_branch_is_left_alone(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/x")
        (w / "b.txt").write_text("committed\n")
        _git(w, "add", "b.txt")
        _git(w, "commit", "-q", "-m", "work")
        _git(w, "push", "-q", "origin", "agent/x")
        (w / "a.txt").write_text("edited\n")
        (w / "new.txt").write_text("untracked\n")

    _, code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w1", work, agent)
    heads = _remote_heads(fork)
    assert code == "0"
    assert result["status"] == "preserved" and result["branch"] == "agent/x-wip" and result["dirty"] is True
    assert heads["agent/x-wip"] == result["sha"]
    assert "work preserved: pushed refs/heads/agent/x-wip" in log
    # the snapshot contains the edit and the untracked file, and sits on top of the agent's commit
    assert _git(work, "show", f"{result['sha']}:a.txt") == "edited\n"
    assert _git(work, "show", f"{result['sha']}:new.txt") == "untracked\n"
    assert _git(work, "rev-parse", f"{result['sha']}^").strip() == heads["agent/x"]
    # the agent's branch, the working tree and the index were not touched
    assert _git(work, "rev-parse", "agent/x").strip() == heads["agent/x"]
    assert _git(work, "branch", "--show-current").strip() == "agent/x"
    assert (work / "a.txt").read_text() == "edited\n"
    assert " M a.txt" in _git(work, "status", "--porcelain")


def test_a_detached_workspace_gets_a_safety_branch_named_after_the_job(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "--detach")
    _, _code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w2", work,
                                lambda w: (w / "n.txt").write_text("x"))
    assert result["status"] == "preserved" and result["branch"] == "agent/safety-job-w2"
    assert _remote_heads(fork)["agent/safety-job-w2"] == result["sha"]
    assert "refs/heads/agent/safety-job-w2" in log


def test_unpushed_commits_are_saved_and_the_exit_code_stays_5(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/y")
        _git(w, "commit", "-q", "--allow-empty", "-m", "work")

    _, code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w3", work, agent)
    assert code == "5"
    assert result["status"] == "preserved" and result["dirty"] is False and result["unpushed"] == ["agent/y"]
    heads = _remote_heads(fork)
    assert heads["agent/y-wip"] == _git(work, "rev-parse", "agent/y").strip()
    assert "agent/y" not in heads  # the agent's own branch is not pushed for it


def test_a_clean_workspace_writes_a_clean_result_and_pushes_nothing(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _, code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w4", work, lambda w: None)
    assert code == "0" and result["status"] == "clean" and "branch" not in result
    assert result["exit_code"] == 0 and result["job"] == "job-w4" and result["start_commit"]
    assert list(_remote_heads(fork)) == ["main"] and "work preserved" not in log


def test_a_failed_push_is_recorded_with_the_reason_and_does_not_change_the_exit_code(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "does-not-exist.git"))
    _, code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w5", work,
                                lambda w: (w / "n.txt").write_text("x"))
    assert code == "0"
    assert result["status"] == "failed" and "git push failed" in result["reason"] and result["local_sha"]
    assert "error: could not preserve the work" in log and "only on this session's disk" in log
    assert _git(work, "cat-file", "-t", result["local_sha"]).strip() == "commit"


def test_a_timeout_still_saves_the_work(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        raise subprocess.TimeoutExpired(cmd, 1)

    _, code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w6", work, None, runner=runner)
    assert code == "124" and result["status"] == "preserved" and result["exit_code"] == 124
    assert result["branch"] in _remote_heads(fork)


def test_a_killed_job_still_saves_the_work(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        raise ns_remote.Terminated(15)

    _, code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-w7", work, None, runner=runner)
    assert code == "143" and result["status"] == "preserved"
    assert result["branch"] in _remote_heads(fork)


def test_a_failing_agent_keeps_its_exit_code_and_its_work_is_saved(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        return types.SimpleNamespace(returncode=3)

    _, code, _, result = _job(ns_remote, tmp_path, monkeypatch, "job-w8", work, None, runner=runner)
    assert code == "3" and result["status"] == "preserved"


def test_an_existing_wip_branch_that_is_not_an_ancestor_is_never_overwritten(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "-c", "agent/x-wip")
    _git(work, "commit", "-q", "--allow-empty", "-m", "someone else")
    _git(work, "push", "-q", "origin", "agent/x-wip")
    other = _remote_heads(fork)["agent/x-wip"]
    _git(work, "switch", "-q", "-C", "agent/x", "main")

    _, _, _, result = _job(ns_remote, tmp_path, monkeypatch, "job-w9", work, lambda w: (w / "n.txt").write_text("x"))
    assert result["branch"] == "agent/safety-job-w9"
    assert _remote_heads(fork)["agent/x-wip"] == other


def test_a_second_snapshot_of_the_same_branch_gets_its_own_branch_instead_of_overwriting(
        ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "-c", "agent/x")
    _, _, _, first = _job(ns_remote, tmp_path, monkeypatch, "job-wa", work, lambda w: (w / "n.txt").write_text("1"))
    (work / "n.txt").unlink()  # back to a clean tree
    _, _, _, second = _job(ns_remote, tmp_path, monkeypatch, "job-wb", work, lambda w: (w / "m.txt").write_text("2"))
    assert first["branch"] == "agent/x-wip" and second["branch"] == "agent/safety-job-wb"
    heads = _remote_heads(fork)
    assert heads["agent/x-wip"] == first["sha"] and heads["agent/safety-job-wb"] == second["sha"]


def test_the_push_is_never_forced(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    pushes = []
    real = ns_remote.git_safe
    monkeypatch.setattr(ns_remote, "git_safe", lambda *a, **k: (pushes.append(a) if a[0] == "push" else None,
                                                                  real(*a, **k))[1])
    _job(ns_remote, tmp_path, monkeypatch, "job-wc", work, lambda w: (w / "n.txt").write_text("x"))
    assert len(pushes) == 1
    assert not any(arg.startswith(("-", "+")) for arg in pushes[0][1:])
    assert pushes[0][1:] == ("origin", pushes[0][2]) and ":refs/heads/agent/safety-job-wc" in pushes[0][2]


def test_exec_jobs_record_a_skipped_result(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _, code, _, result = _job(ns_remote, tmp_path, monkeypatch, "job-wd", work,
                              lambda w: (w / "n.txt").write_text("x"), mode="exec",
                              runner=lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert code == "0" and result["status"] == "skipped" and list(_remote_heads(fork)) == ["main"]


def test_a_job_that_fails_before_it_has_a_workspace_still_writes_a_result(ns_remote, tmp_path, monkeypatch):
    def broken(*a):
        raise ns_remote.JobError("no such branch", code=4)

    job = tmp_path / "jobs" / "job-we"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "run", "prompt": "p", "repo": {"slug": "a/b"}}))
    monkeypatch.setattr(ns_remote, "prepare", broken)
    monkeypatch.setattr(ns_remote.signal, "signal", lambda *a: None)
    ns_remote.cmd_run("job-we")
    assert (job / "exit_code").read_text() == "4"
    assert json.loads((job / "result.json").read_text())["status"] == "skipped"


def test_a_crash_while_saving_does_not_stop_the_exit_code(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    monkeypatch.setattr(ns_remote, "preserve_work", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    _folder, code, log, _ = _job(ns_remote, tmp_path, monkeypatch, "job-wf", work, lambda w: None)
    assert code == "0" and "couldn't save the job's results" in log


# ------------------------------------------------------------------ conversation state


def _kiro(tmp_path, monkeypatch, name="kiro-a"):
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    monkeypatch.setenv("NS_KIRO_DIR", str(root))
    return root


@posix_only
def test_saving_does_not_depend_on_copying_extended_attributes(ns_remote, tmp_path, monkeypatch):
    # The shared storage mount rejects xattr copies with ENOTSUPP (errno 524), which shutil.copy2 does.
    def refuse(*args, **kwargs):
        raise OSError(524, "Unknown error 524")

    monkeypatch.setattr(ns_remote.shutil, "copy2", refuse)
    monkeypatch.setattr(ns_remote.shutil, "copystat", refuse)
    src, dst = tmp_path / "a.json", tmp_path / "b.json"
    src.write_text("{}")
    past = time.time() - 7200
    os.utime(str(src), (past, past))
    ns_remote.copy_with_mtime(src, dst)
    assert dst.read_text() == "{}" and abs(dst.stat().st_mtime - past) < 2

@posix_only
def test_conversation_files_written_by_the_job_are_saved_to_the_job_folder(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions" / "old").mkdir(parents=True)
    old = kiro / "sessions" / "old" / "history.json"
    old.write_text("from an earlier job")
    past = time.time() - 3600
    os.utime(str(old), (past, past))
    (kiro / "settings").mkdir()
    (kiro / "settings" / "cli.json").write_text("{}")

    def agent(w):
        (kiro / "sessions" / "s1").mkdir(parents=True)
        (kiro / "sessions" / "s1" / "history.json").write_text("hello")
        (kiro / "session-index").mkdir()
        (kiro / "session-index" / "idx.json").write_text("{}")
        (kiro / "identities").mkdir()
        (kiro / "identities" / "token").write_text("secret")

    job, _, log, _ = _job(ns_remote, tmp_path, monkeypatch, "job-s1", work, agent)
    saved = sorted(str(p.relative_to(job / "kiro-state")) for p in (job / "kiro-state").rglob("*") if p.is_file())
    assert saved == ["session-index/idx.json", "sessions/s1/history.json", "state-complete"]
    assert "saved 2 Kiro conversation files for ns resume" in log


def test_exec_jobs_do_not_save_conversation_state(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions").mkdir()
    (kiro / "sessions" / "x.json").write_text("x")
    job, *_ = _job(ns_remote, tmp_path, monkeypatch, "job-s2", work, lambda w: None, mode="exec",
                   runner=lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert not (job / "kiro-state").exists()


def test_saved_state_has_a_size_limit(ns_remote, tmp_path, monkeypatch):
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions").mkdir()
    (kiro / "sessions" / "a.json").write_text("12345")
    (kiro / "sessions" / "b.json").write_text("12345")
    monkeypatch.setattr(ns_remote, "STATE_MAX_BYTES", 7)
    messages = []
    job = tmp_path / "out"
    job.mkdir()
    assert ns_remote.save_kiro_state(job, time.time() - 10, messages.append) == 1
    assert any("not saving" in m for m in messages)


def test_restore_copies_saved_state_without_overwriting_existing_files(ns_remote, tmp_path, monkeypatch):
    saved = tmp_path / "jobs" / "job-prev" / "kiro-state"
    (saved / "sessions" / "s1").mkdir(parents=True)
    (saved / "sessions" / "s1" / "history.json").write_text("saved")
    (saved / "sessions" / "s1" / "half.json.tmp").write_text("partial")
    (saved / "session-index").mkdir()
    (saved / "session-index" / "idx.json").write_text("saved idx")
    (saved / "agents").mkdir()
    (saved / "agents" / "evil.json").write_text("{}")  # not a conversation path: never restored
    kiro = _kiro(tmp_path, monkeypatch, "kiro-fresh")
    (kiro / "session-index").mkdir()
    (kiro / "session-index" / "idx.json").write_text("live")
    messages = []
    assert ns_remote.restore_kiro_state("job-prev", messages.append) == 1
    assert (kiro / "sessions" / "s1" / "history.json").read_text() == "saved"
    assert (kiro / "session-index" / "idx.json").read_text() == "live"
    assert not (kiro / "agents").exists() and not (kiro / "sessions" / "s1" / "half.json.tmp").exists()
    assert messages == ["restored 1 Kiro conversation files saved by job job-prev"]
    assert ns_remote.restore_kiro_state("job-none", messages.append) == 0


def test_a_resume_job_restores_the_conversation_before_the_agent_starts_and_saves_it_again(
        ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    saved = tmp_path / "jobs" / "job-prev" / "kiro-state" / "sessions" / "s1"
    saved.mkdir(parents=True)
    (saved / "history.json").write_text("turn 1")
    kiro = _kiro(tmp_path, monkeypatch, "kiro-fresh")
    seen = {}

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        seen["history"] = (kiro / "sessions" / "s1" / "history.json").read_text()
        (kiro / "sessions" / "s1" / "history.json").write_text("turn 1, turn 2")
        return types.SimpleNamespace(returncode=0)

    job, code, log, _ = _job(ns_remote, tmp_path, monkeypatch, "job-r1", work, None, mode="resume", runner=runner)
    assert seen["history"] == "turn 1" and code == "0"
    assert (job / "kiro-state" / "sessions" / "s1" / "history.json").read_text() == "turn 1, turn 2"
    assert "restored 1 Kiro conversation files saved by job job-prev" in log


# ------------------------------------------------------------------ rebuilding the workspace on a fresh session


@pytest.fixture
def fresh_session(ns_remote, tmp_path, monkeypatch):
    """An upstream and a fork on disk, a finished job 'job-old' whose workspace is gone, and empty caches."""
    upstream, fork, seed = tmp_path / "up.git", tmp_path / "fork.git", tmp_path / "seed"
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(upstream))
    _git(tmp_path, "init", "--bare", "-q", "-b", "main", str(fork))
    _git(tmp_path, "init", "-q", "-b", "main", str(seed))
    (seed / "a.txt").write_text("base\n")
    _git(seed, "add", "a.txt")
    _git(seed, "commit", "-q", "-m", "base")
    _git(seed, "remote", "add", "origin", str(upstream))
    _git(seed, "remote", "add", "fork", str(fork))
    _git(seed, "push", "-q", "origin", "main")
    _git(seed, "push", "-q", "fork", "main")
    base = _git(seed, "rev-parse", "HEAD").strip()
    _git(seed, "switch", "-q", "-c", "agent/x-wip")
    (seed / "wip.txt").write_text("saved work\n")
    _git(seed, "add", "wip.txt")
    _git(seed, "commit", "-q", "-m", "wip")
    _git(seed, "push", "-q", "fork", "agent/x-wip")
    wip = _git(seed, "rev-parse", "HEAD").strip()

    monkeypatch.setattr(ns_remote, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(ns_remote, "REPO_CACHE", tmp_path / "repos")
    old = tmp_path / "jobs" / "job-old"
    old.mkdir()
    repo = {"slug": "a/b", "upstream": str(upstream), "fork": str(fork)}
    (old / "spec.json").write_text(json.dumps({"mode": "run", "prompt": "p", "repo": repo, "base": None}))
    (old / "workdir").write_text(str(tmp_path / "work" / "job-old"))
    return types.SimpleNamespace(old=old, base=base, wip=wip, repo=repo, workdir=tmp_path / "work" / "job-old")


def _prepare_resume(ns_remote, previous="job-old"):
    messages = []
    spec = {"mode": "resume", "resume_job": previous, "prompt": "more", "repo": {"slug": "a/b"}}
    workdir, lock = ns_remote.prepare("job-new", spec, messages.append)
    return workdir, lock, spec, messages


@posix_only
def test_resume_rebuilds_the_workspace_at_the_saved_work_when_the_session_is_gone(ns_remote, fresh_session):
    (fresh_session.old / "result.json").write_text(json.dumps({
        "status": "preserved", "branch": "agent/x-wip", "sha": fresh_session.wip,
        "start_commit": fresh_session.base}))
    workdir, lock, spec, messages = _prepare_resume(ns_remote)
    assert workdir == fresh_session.workdir and lock is not None
    lock.close()
    assert (workdir / "wip.txt").read_text() == "saved work\n"
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.wip
    assert "agent/x-wip" in spec["_restored"] and fresh_session.wip[:12] in spec["_restored"]
    assert any("rebuilt at the work saved on agent/x-wip" in m for m in messages)


@posix_only
def test_resume_falls_back_to_the_start_commit_and_then_the_default_branch(ns_remote, fresh_session):
    (fresh_session.old / "result.json").write_text(json.dumps({
        "status": "failed", "sha": "0" * 40, "head_sha": "1" * 40, "start_commit": fresh_session.base}))
    workdir, lock, spec, messages = _prepare_resume(ns_remote)
    lock.close()
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.base
    assert "started from" in spec["_restored"]

    import shutil
    shutil.rmtree(str(workdir))
    (fresh_session.old / "result.json").unlink()  # a job killed before it could save anything
    workdir, lock, spec, messages = _prepare_resume(ns_remote)
    lock.close()
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.base
    assert "left no saved work" in spec["_restored"] and any("Its uncommitted work is lost" in m for m in messages)


@posix_only
def test_resume_of_a_resume_job_finds_the_repository_through_the_chain(ns_remote, fresh_session, tmp_path):
    middle = tmp_path / "jobs" / "job-mid"
    middle.mkdir()
    (middle / "spec.json").write_text(json.dumps({"mode": "resume", "resume_job": "job-old", "repo": {"slug": "a/b"}}))
    (middle / "workdir").write_text(str(fresh_session.workdir))
    (middle / "result.json").write_text(json.dumps({"sha": fresh_session.wip}))
    workdir, lock, *_ = _prepare_resume(ns_remote, "job-mid")
    lock.close()
    assert (workdir / "wip.txt").exists()


@posix_only
def test_resume_with_an_unknown_repository_is_a_workspace_gone_error(ns_remote, fresh_session):
    (fresh_session.old / "spec.json").write_text(json.dumps({"mode": "run", "repo": {"slug": "a/b"}}))
    with pytest.raises(ns_remote.JobError, match="repository is unknown") as raised:
        _prepare_resume(ns_remote)
    assert raised.value.code == 4 and raised.value.reason == "workspace-gone"


@posix_only
def test_resume_in_the_same_session_still_uses_the_existing_workspace(ns_remote, fresh_session):
    fresh_session.workdir.mkdir(parents=True)
    workdir, lock, spec, _ = _prepare_resume(ns_remote)
    lock.close()
    assert workdir == fresh_session.workdir and "_restored" not in spec
    assert not (ns_remote.REPO_CACHE).exists()  # nothing was fetched


@posix_only
def test_a_rebuilt_workspace_is_announced_to_the_agent(ns_remote, fresh_session, tmp_path, monkeypatch):
    seen = []
    spec = {"mode": "resume", "resume_job": "job-old", "prompt": "do more", "repo": {"slug": "a/b"}}
    monkeypatch.setattr(ns_remote.subprocess, "run", REAL_RUN)
    (fresh_session.old / "result.json").write_text(json.dumps({"sha": fresh_session.wip}))
    job = tmp_path / "jobs" / "job-rb"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps(spec))
    _patch_runner(ns_remote, monkeypatch, lambda cmd, **kw: seen.append(cmd) or types.SimpleNamespace(returncode=0))
    monkeypatch.setattr(ns_remote.signal, "signal", lambda *a: None)
    monkeypatch.setenv("NS_KIRO_DIR", str(tmp_path / "kiro-x"))
    ns_remote.MARKER_DIR.mkdir(exist_ok=True)
    ns_remote.cmd_run("job-rb")
    assert seen[0][:3] == ["/app/run.sh", "resume", seen[0][2]]
    assert "was rebuilt at the saved work" in seen[0][2] and seen[0][2].endswith("Task:\ndo more")
    assert "could not be restored" in seen[0][2]  # job-old saved no conversation files
    assert (job / "exit_code").read_text() == "0"
    assert json.loads((job / "result.json").read_text())["status"] == "clean"


# ------------------------------------------------------------------ audit fixes: shutdown path


def _fail_plain_ls_remote(ns_remote, monkeypatch):
    """Make the push check's `git ls-remote origin` fail, as when the network drops; the push itself works."""
    real = ns_remote.git_safe

    def fake(*args, **kw):
        if args[0] == "ls-remote" and len(args) == 2:
            return subprocess.CompletedProcess(args, 128, "", "fatal: unable to access origin")
        return real(*args, **kw)

    monkeypatch.setattr(ns_remote, "git_safe", fake)


@posix_only
def test_unpushed_work_treats_a_failed_ls_remote_as_not_pushed(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    start = _git(work, "rev-parse", "HEAD").strip()
    _git(work, "switch", "-q", "-c", "agent/z")
    _git(work, "commit", "-q", "--allow-empty", "-m", "work")
    _git(work, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    messages = []
    assert ns_remote.unpushed_work(work, start, messages.append) == ["agent/z"]
    assert any("couldn't check" in m for m in messages)


@posix_only
def test_unpushed_work_ignores_branches_of_other_worktrees_of_the_same_repository(ns_remote, tmp_path):
    # Concurrent jobs share one bare repository, so refs/heads/ also holds the other jobs' branches.
    _fork, work = _repo(tmp_path)
    start = _git(work, "rev-parse", "HEAD").strip()
    other = tmp_path / "other-job"
    _git(work, "worktree", "add", "-q", "-b", "agent/other", str(other), start)
    _git(other, "commit", "-q", "--allow-empty", "-m", "someone else's unpushed work")
    messages = []
    assert ns_remote.unpushed_work(work, start, messages.append) == []
    _git(work, "switch", "-q", "-c", "agent/mine")
    _git(work, "commit", "-q", "--allow-empty", "-m", "mine")
    _git(work, "switch", "-q", "--detach", start)  # moving away from the branch must not hide it
    assert ns_remote.unpushed_work(work, start, messages.append) == ["agent/mine"]

@posix_only
def test_commits_are_still_pushed_to_a_safety_branch_when_ls_remote_fails(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _fail_plain_ls_remote(ns_remote, monkeypatch)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/z")
        _git(w, "commit", "-q", "--allow-empty", "-m", "work")

    _, code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-ls", work, agent)
    assert code == "5" and result["status"] == "preserved"
    assert _remote_heads(fork)["agent/z-wip"] == _git(work, "rev-parse", "agent/z").strip()


@posix_only
def test_a_hung_git_read_times_out_instead_of_blocking_the_runner(ns_remote, tmp_path, monkeypatch):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexec sleep 30\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(ns_remote, "GIT_TIMEOUT_SECONDS", 1)
    began = time.monotonic()
    result = ns_remote.git_read("ls-remote", "origin", cwd=tmp_path)
    assert result.returncode == 124 and "timed out" in result.stderr
    assert time.monotonic() - began < 10


@posix_only
def test_an_used_up_shutdown_budget_still_writes_result_and_exit_code(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    monkeypatch.setattr(ns_remote, "SHUTDOWN_BUDGET_SECONDS", 0)
    _job_dir, code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-bud", work,
                                       lambda w: (w / "n.txt").write_text("x"))
    assert code == "0" and result["status"] == "failed" and "n.txt" not in str(_remote_heads(fork))
    assert list(_remote_heads(fork)) == ["main"]
    assert ns_remote.shutdown_time_left() is None  # the budget does not outlive save_results


@posix_only
def test_a_signal_right_after_the_handlers_are_set_still_writes_exit_code(ns_remote, tmp_path, monkeypatch):
    def hit(*args):
        raise ns_remote.Terminated(15)

    monkeypatch.setattr(ns_remote, "boot_id", hit)  # first thing cmd_run does after installing the handler
    _fork, work = _repo(tmp_path)
    _job_dir, code, log, _result = _job(ns_remote, tmp_path, monkeypatch, "job-gap", work, lambda w: None)
    assert code == "143" and "terminated by signal 15" in log


@posix_only
def test_exit_code_write_is_retried_and_falls_back_to_the_local_disk(ns_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(ns_remote, "EXIT_WRITE_BACKOFF", (0, 0, 0))
    job = tmp_path / "jobs" / "job-ec"
    job.mkdir()
    real = ns_remote.write_atomic
    calls = []

    def flaky(path, text):
        calls.append(path.name)
        if len(calls) < 3:
            raise OSError("stalled")
        real(path, text)

    monkeypatch.setattr(ns_remote, "write_atomic", flaky)
    assert ns_remote.write_exit_code(job, "job-ec", 7, lambda m: None) is True
    assert (job / "exit_code").read_text() == "7" and len(calls) == 3

    messages = []
    other = tmp_path / "jobs" / "job-ec2"
    other.mkdir()
    monkeypatch.setattr(ns_remote, "write_atomic", lambda path, text: (_ for _ in ()).throw(OSError("stalled")))
    assert ns_remote.write_exit_code(other, "job-ec2", 9, messages.append) is False
    assert any("could not write exit_code" in m for m in messages)
    assert ns_remote.exit_fallback_file("job-ec2").read_text() == "9"
    assert ns_remote.job_state("job-ec2") == "finished:9"


# ------------------------------------------------------------------ audit fixes: safety snapshot contents


@posix_only
def test_secrets_big_files_and_dependency_folders_stay_off_the_safety_branch(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    monkeypatch.setattr(ns_remote, "SAFETY_MAX_FILE_BYTES", 50)

    def agent(w):
        (w / "ok.txt").write_text("fine\n")
        (w / ".env.example").write_text("A=\n")
        (w / ".env").write_text("TOKEN=secret\n")
        (w / "deploy.pem").write_text("key")
        (w / "id_rsa").write_text("key")
        (w / "credentials.json").write_text("{}")
        (w / "big.bin").write_text("x" * 100)
        (w / "node_modules" / "p").mkdir(parents=True)
        (w / "node_modules" / "p" / "i.js").write_text("js")

    _, _code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-sec", work, agent)
    tree = _git(work, "ls-tree", "-r", "--name-only", result["sha"]).split()
    assert "ok.txt" in tree and ".env.example" in tree
    for name in (".env", "deploy.pem", "id_rsa", "credentials.json", "big.bin", "node_modules/p/i.js"):
        assert name not in tree
    skipped = {item["path"]: item["reason"] for item in result["skipped"]}
    assert set(skipped) == {".env", "deploy.pem", "id_rsa", "credentials.json", "big.bin", "node_modules/p/i.js"}
    assert result["skipped_total"] == 6 and "untracked files were not put" in log


# ------------------------------------------------------------------ audit fixes: conversation state


@posix_only
def test_only_this_jobs_sessions_are_saved_not_other_recent_ones(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions" / "other").mkdir(parents=True)
    (kiro / "sessions" / "other" / "history.json").write_text("someone else's, written a moment ago")

    def agent(w):
        (kiro / "sessions" / "mine").mkdir(parents=True)
        (kiro / "sessions" / "mine" / "history.json").write_text("mine")
        (kiro / "sessions" / "mine" / "early.json").write_text("written first")

    job, *_ = _job(ns_remote, tmp_path, monkeypatch, "job-own", work, agent)
    saved = sorted(str(p.relative_to(job / "kiro-state")) for p in (job / "kiro-state").rglob("*") if p.is_file())
    assert saved == ["sessions/mine/early.json", "sessions/mine/history.json", "state-complete"]
    assert not (job / "kiro-state" / "state-incomplete").exists()


def _saved_job(tmp_path, job, files, resume_job=None, markers=("state-complete",)):
    folder = tmp_path / "jobs" / job
    for rel, text in files.items():
        (folder / "kiro-state" / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / "kiro-state" / rel).write_text(text)
    for marker in markers:
        (folder / "kiro-state" / marker).write_text("1")
    (folder / "spec.json").write_text(json.dumps({"resume_job": resume_job} if resume_job else {}))
    return folder


@posix_only
def test_restore_walks_the_chain_of_resumed_jobs_newest_first(ns_remote, tmp_path, monkeypatch):
    _saved_job(tmp_path, "job-c1", {"sessions/s0/h.json": "old", "sessions/s9/h.json": "old nine"})
    _saved_job(tmp_path, "job-c2", {"sessions/s9/h.json": "new nine"}, resume_job="job-c1")
    kiro = _kiro(tmp_path, monkeypatch, "kiro-fresh")
    carried = set()
    assert ns_remote.restore_kiro_state("job-c2", lambda m: None, carried) == 2
    assert (kiro / "sessions" / "s0" / "h.json").read_text() == "old"
    assert (kiro / "sessions" / "s9" / "h.json").read_text() == "new nine"
    assert carried == {("sessions", "s0"), ("sessions", "s9")}


@posix_only
def test_a_newer_saved_file_replaces_an_older_existing_one_but_not_the_other_way(ns_remote, tmp_path, monkeypatch):
    saved = _saved_job(tmp_path, "job-n1", {"sessions/s1/a.json": "saved", "sessions/s1/b.json": "saved"})
    kiro = _kiro(tmp_path, monkeypatch, "kiro-reused")
    (kiro / "sessions" / "s1").mkdir(parents=True)
    old, new = kiro / "sessions" / "s1" / "a.json", kiro / "sessions" / "s1" / "b.json"
    old.write_text("stale copy from an earlier job")
    new.write_text("live")
    now = time.time()
    os.utime(str(old), (now - 7200, now - 7200))
    os.utime(str(saved / "kiro-state" / "sessions" / "s1" / "a.json"), (now - 3600, now - 3600))
    os.utime(str(saved / "kiro-state" / "sessions" / "s1" / "b.json"), (now - 3600, now - 3600))
    assert ns_remote.restore_kiro_state("job-n1", lambda m: None) == 1
    assert old.read_text() == "saved" and new.read_text() == "live"


@posix_only
def test_restore_ignores_a_save_that_never_completed(ns_remote, tmp_path, monkeypatch):
    _saved_job(tmp_path, "job-half", {"sessions/s1/h.json": "partial"}, markers=("state-incomplete",))
    _saved_job(tmp_path, "job-done", {"sessions/s1/h.json": "whole"}, markers=("state-incomplete", "state-complete"))
    kiro = _kiro(tmp_path, monkeypatch, "kiro-fresh")
    messages = []
    assert ns_remote.restore_kiro_state("job-half", messages.append) == 0
    assert any("incomplete" in m for m in messages) and not (kiro / "sessions").exists()
    assert ns_remote.restore_kiro_state("job-done", messages.append) == 1


@posix_only
def test_a_resume_job_saves_the_sessions_it_restored_even_if_unchanged(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    _saved_job(tmp_path, "job-prev", {"sessions/s1/history.json": "turn 1"})
    _kiro(tmp_path, monkeypatch, "kiro-fresh")
    job, code, _log, _ = _job(ns_remote, tmp_path, monkeypatch, "job-r2", work, None, mode="resume",
                              runner=lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert code == "0"
    assert (job / "kiro-state" / "sessions" / "s1" / "history.json").read_text() == "turn 1"
    assert (job / "kiro-state" / "state-complete").exists()


def test_result_json_carries_whole_log_counts(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    _, _code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-counts-w9", work, lambda w: None)
    assert result["counts"] == {"tools": 0, "subagents": 0, "blocked": 0, "truncated": False, "guard": []}


# --- r10-remote: snapshot failure, detached commits, nested repositories ---

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote imports fcntl")


@linux_only
def test_a_failed_snapshot_still_pushes_the_committed_branch(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def broken(*_a, **_k):
        raise ns_remote.JobError("git add failed: simulated")

    monkeypatch.setattr(ns_remote, "safety_commit", broken)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/r10a")
        (w / "b.txt").write_text("committed\n")
        _git(w, "add", "b.txt")
        _git(w, "commit", "-q", "-m", "work")
        (w / "new.txt").write_text("untracked\n")

    _, _code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-r10a", work, agent)
    heads = _remote_heads(fork)
    assert heads["agent/r10a-wip"] == _git(work, "rev-parse", "agent/r10a").strip()
    assert result["status"] == "failed" and "git add failed" in result["reason"]


@linux_only
def test_commits_made_on_a_detached_head_are_pushed_after_switching_branch(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "--detach")
        (w / "d.txt").write_text("detached\n")
        _git(w, "add", "d.txt")
        _git(w, "commit", "-q", "-m", "detached work")
        _git(w, "switch", "-q", "-c", "agent/r10b", "main")

    _, _code, _log, result = _job(ns_remote, tmp_path, monkeypatch, "job-r10b", work, agent)
    heads = _remote_heads(fork)
    assert result["status"] == "preserved"
    assert heads["agent/safety-job-r10b-1"] == result["sha"]
    assert _git(work, "show", f"{result['sha']}:d.txt") == "detached\n"
    assert set(heads) <= {"main", "agent/safety-job-r10b-1"}
    assert _code == "0"  # saved, but a reflog-only commit does not fail the job


@linux_only
def test_an_amended_and_pushed_branch_leaves_no_safety_branch(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/r10d")
        (w / "b.txt").write_text("first\n")
        _git(w, "add", "b.txt")
        _git(w, "commit", "-q", "-m", "work")
        (w / "b.txt").write_text("second\n")
        _git(w, "commit", "-q", "-a", "--amend", "-m", "work, amended")
        _git(w, "push", "-q", "origin", "agent/r10d")

    _, code, _log, _result = _job(ns_remote, tmp_path, monkeypatch, "job-r10d", work, agent)
    assert code == "0"
    assert set(_remote_heads(fork)) == {"main", "agent/r10d"}


@linux_only
def test_a_commit_thrown_away_by_reset_is_not_unpushed_work(ns_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/r10e")
        (w / "b.txt").write_text("keep\n")
        _git(w, "add", "b.txt")
        _git(w, "commit", "-q", "-m", "keep")
        (w / "c.txt").write_text("drop\n")
        _git(w, "add", "c.txt")
        _git(w, "commit", "-q", "-m", "drop")
        _git(w, "reset", "-q", "--hard", "HEAD~1")
        _git(w, "push", "-q", "origin", "agent/r10e")

    _, code, _log, _result = _job(ns_remote, tmp_path, monkeypatch, "job-r10e", work, agent)
    assert code == "0"
    assert set(_remote_heads(fork)) == {"main", "agent/r10e"}


@linux_only
def test_an_untracked_nested_repository_is_skipped_and_reported(ns_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)

    def agent(w):
        (w / "a.txt").write_text("edited\n")
        sub = w / "sub"
        sub.mkdir()
        _git(sub, "init", "-q")
        (sub / "f.txt").write_text("x")

    _, _code, log, result = _job(ns_remote, tmp_path, monkeypatch, "job-r10c", work, agent)
    assert result["status"] == "preserved"
    assert {"path": "sub/", "reason": "nested git repository"} in result["skipped"]
    assert "sub/ is a nested git repository" in log
    assert "160000" not in _git(work, "ls-tree", "-r", result["sha"])


@posix_only
def test_a_changed_tracked_secret_stays_out_of_the_safety_commit(ns_remote, tmp_path):
    _, work = _repo(tmp_path)
    (work / ".env").write_text("A=1\n")
    _git(work, "add", ".env")
    _git(work, "commit", "-q", "-m", "env")
    head = _git(work, "rev-parse", "HEAD").strip()
    (work / ".env").write_text("AWS=AKIAABCDEFGHIJKLMNOP\n")
    (work / "a.txt").write_text("edited\n")
    skipped = []
    sha = ns_remote.safety_commit(work, "job-s1", head, skipped)
    assert _git(work, "show", f"{sha}:.env") == "A=1\n"  # the HEAD blob, not the new secret
    assert _git(work, "show", f"{sha}:a.txt") == "edited\n"
    assert {"path": ".env", "reason": "looks like a secret"} in skipped
    assert (work / ".env").read_text() == "AWS=AKIAABCDEFGHIJKLMNOP\n"  # the working tree is untouched


@posix_only
def test_a_claude_budget_stop_is_recorded_saved_and_not_a_handoff(ns_remote, tmp_path, monkeypatch):
    _, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "a.txt").write_text("half done\n")
        kw["stdout"].write(b"[claude] result: error_max_budget_usd, 9 turns, 20.5 usd\nThrottlingException\n")
        return types.SimpleNamespace(returncode=1)

    monkeypatch.setattr(ns_remote.subprocess, "run", REAL_RUN)
    spec = {"mode": "run", "prompt": "p", "_context": "c", "engine": "claude", "repo": {"slug": "a/b"}}
    job = _run_job(ns_remote, tmp_path, monkeypatch, "job-bud", runner, spec, prepare=lambda *a: (work, None))
    result = json.loads((job / "result.json").read_text())
    assert result["reason"] == "budget-exceeded"
    assert result["engine_unavailable"] is None
    assert result["status"] == "preserved" and result["branch"].startswith("agent/")  # safety commit and push ran
    assert "engine unavailable" not in (job / "output.log").read_text()
    assert _git(work, "show", f"{result['sha']}:a.txt") == "half done\n"
