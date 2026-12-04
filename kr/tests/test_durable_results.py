"""Durable results: the safety branch and result.json at the end of a job, and conversation state for kr resume."""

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

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="kr-remote runs only on the Linux microVM (fcntl)")

REAL_RUN = subprocess.run


@pytest.fixture(name="kr_remote")
def load_kr_remote(tmp_path, monkeypatch):
    """kiro/kr-remote as a module, with the jobs and work folders in tmp_path (as in test_runtime.py)."""
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    monkeypatch.setenv("KR_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("KR_WORK_ROOT", str(tmp_path / "work"))
    loader = importlib.machinery.SourceFileLoader("kr_remote_durable", str(SCRIPT))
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


def _job(kr_remote, tmp_path, monkeypatch, job_id, work, agent, mode="run", runner=None):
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
    monkeypatch.setattr(kr_remote.subprocess, "run", REAL_RUN)
    job = _run_job(kr_remote, tmp_path, monkeypatch, job_id, runner or run, spec, prepare=lambda *a: (work, None))
    result_file = job / "result.json"
    result = json.loads(result_file.read_text()) if result_file.exists() else None
    return job, (job / "exit_code").read_text(), (job / "output.log").read_text(), result


def _remote_heads(fork):
    out = _git(fork, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/")
    return dict(line.split() for line in out.splitlines())


def test_uncommitted_changes_go_to_a_wip_branch_and_the_agents_branch_is_left_alone(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/x")
        (w / "b.txt").write_text("committed\n")
        _git(w, "add", "b.txt")
        _git(w, "commit", "-q", "-m", "work")
        _git(w, "push", "-q", "origin", "agent/x")
        (w / "a.txt").write_text("edited\n")
        (w / "new.txt").write_text("untracked\n")

    _, code, log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w1", work, agent)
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


def test_a_detached_workspace_gets_a_safety_branch_named_after_the_job(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "--detach")
    _, _code, log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w2", work,
                                lambda w: (w / "n.txt").write_text("x"))
    assert result["status"] == "preserved" and result["branch"] == "agent/safety-job-w2"
    assert _remote_heads(fork)["agent/safety-job-w2"] == result["sha"]
    assert "refs/heads/agent/safety-job-w2" in log


def test_unpushed_commits_are_saved_and_the_exit_code_stays_5(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def agent(w):
        _git(w, "switch", "-q", "-c", "agent/y")
        _git(w, "commit", "-q", "--allow-empty", "-m", "work")

    _, code, _log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w3", work, agent)
    assert code == "5"
    assert result["status"] == "preserved" and result["dirty"] is False and result["unpushed"] == ["agent/y"]
    heads = _remote_heads(fork)
    assert heads["agent/y-wip"] == _git(work, "rev-parse", "agent/y").strip()
    assert "agent/y" not in heads  # the agent's own branch is not pushed for it


def test_a_clean_workspace_writes_a_clean_result_and_pushes_nothing(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _, code, log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w4", work, lambda w: None)
    assert code == "0" and result["status"] == "clean" and "branch" not in result
    assert result["exit_code"] == 0 and result["job"] == "job-w4" and result["start_commit"]
    assert list(_remote_heads(fork)) == ["main"] and "work preserved" not in log


def test_a_failed_push_is_recorded_with_the_reason_and_does_not_change_the_exit_code(kr_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    _git(work, "remote", "set-url", "origin", str(tmp_path / "does-not-exist.git"))
    _, code, log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w5", work,
                                lambda w: (w / "n.txt").write_text("x"))
    assert code == "0"
    assert result["status"] == "failed" and "git push failed" in result["reason"] and result["local_sha"]
    assert "error: could not preserve the work" in log and "only on this session's disk" in log
    assert _git(work, "cat-file", "-t", result["local_sha"]).strip() == "commit"


def test_a_timeout_still_saves_the_work(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        raise subprocess.TimeoutExpired(cmd, 1)

    _, code, _log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w6", work, None, runner=runner)
    assert code == "124" and result["status"] == "preserved" and result["exit_code"] == 124
    assert result["branch"] in _remote_heads(fork)


def test_a_killed_job_still_saves_the_work(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        raise kr_remote.Terminated(15)

    _, code, _log, result = _job(kr_remote, tmp_path, monkeypatch, "job-w7", work, None, runner=runner)
    assert code == "143" and result["status"] == "preserved"
    assert result["branch"] in _remote_heads(fork)


def test_a_failing_agent_keeps_its_exit_code_and_its_work_is_saved(kr_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)

    def runner(cmd, **kw):
        if cmd[0] != "/app/run.sh":
            return REAL_RUN(cmd, **kw)
        (work / "n.txt").write_text("x")
        return types.SimpleNamespace(returncode=3)

    _, code, _, result = _job(kr_remote, tmp_path, monkeypatch, "job-w8", work, None, runner=runner)
    assert code == "3" and result["status"] == "preserved"


def test_an_existing_wip_branch_that_is_not_an_ancestor_is_never_overwritten(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "-c", "agent/x-wip")
    _git(work, "commit", "-q", "--allow-empty", "-m", "someone else")
    _git(work, "push", "-q", "origin", "agent/x-wip")
    other = _remote_heads(fork)["agent/x-wip"]
    _git(work, "switch", "-q", "-C", "agent/x", "main")

    _, _, _, result = _job(kr_remote, tmp_path, monkeypatch, "job-w9", work, lambda w: (w / "n.txt").write_text("x"))
    assert result["branch"] == "agent/safety-job-w9"
    assert _remote_heads(fork)["agent/x-wip"] == other


def test_a_second_snapshot_of_the_same_branch_gets_its_own_branch_instead_of_overwriting(
        kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _git(work, "switch", "-q", "-c", "agent/x")
    _, _, _, first = _job(kr_remote, tmp_path, monkeypatch, "job-wa", work, lambda w: (w / "n.txt").write_text("1"))
    (work / "n.txt").unlink()  # back to a clean tree
    _, _, _, second = _job(kr_remote, tmp_path, monkeypatch, "job-wb", work, lambda w: (w / "m.txt").write_text("2"))
    assert first["branch"] == "agent/x-wip" and second["branch"] == "agent/safety-job-wb"
    heads = _remote_heads(fork)
    assert heads["agent/x-wip"] == first["sha"] and heads["agent/safety-job-wb"] == second["sha"]


def test_the_push_is_never_forced(kr_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    pushes = []
    real = kr_remote.git_safe
    monkeypatch.setattr(kr_remote, "git_safe", lambda *a, **k: (pushes.append(a) if a[0] == "push" else None,
                                                                  real(*a, **k))[1])
    _job(kr_remote, tmp_path, monkeypatch, "job-wc", work, lambda w: (w / "n.txt").write_text("x"))
    assert len(pushes) == 1
    assert not any(arg.startswith(("-", "+")) for arg in pushes[0][1:])
    assert pushes[0][1:] == ("origin", pushes[0][2]) and ":refs/heads/agent/safety-job-wc" in pushes[0][2]


def test_exec_jobs_record_a_skipped_result(kr_remote, tmp_path, monkeypatch):
    fork, work = _repo(tmp_path)
    _, code, _, result = _job(kr_remote, tmp_path, monkeypatch, "job-wd", work,
                              lambda w: (w / "n.txt").write_text("x"), mode="exec",
                              runner=lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert code == "0" and result["status"] == "skipped" and list(_remote_heads(fork)) == ["main"]


def test_a_job_that_fails_before_it_has_a_workspace_still_writes_a_result(kr_remote, tmp_path, monkeypatch):
    def broken(*a):
        raise kr_remote.JobError("no such branch", code=4)

    job = tmp_path / "jobs" / "job-we"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps({"mode": "run", "prompt": "p", "repo": {"slug": "a/b"}}))
    monkeypatch.setattr(kr_remote, "prepare", broken)
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    kr_remote.cmd_run("job-we")
    assert (job / "exit_code").read_text() == "4"
    assert json.loads((job / "result.json").read_text())["status"] == "skipped"


def test_a_crash_while_saving_does_not_stop_the_exit_code(kr_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    monkeypatch.setattr(kr_remote, "preserve_work", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    _folder, code, log, _ = _job(kr_remote, tmp_path, monkeypatch, "job-wf", work, lambda w: None)
    assert code == "0" and "couldn't save the job's results" in log


# ------------------------------------------------------------------ conversation state


def _kiro(tmp_path, monkeypatch, name="kiro-a"):
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    monkeypatch.setenv("KR_KIRO_DIR", str(root))
    return root


@posix_only
def test_conversation_files_written_by_the_job_are_saved_to_the_job_folder(kr_remote, tmp_path, monkeypatch):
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

    job, _, log, _ = _job(kr_remote, tmp_path, monkeypatch, "job-s1", work, agent)
    saved = sorted(str(p.relative_to(job / "kiro-state")) for p in (job / "kiro-state").rglob("*") if p.is_file())
    assert saved == ["session-index/idx.json", "sessions/s1/history.json"]
    assert "saved 2 Kiro conversation files for kr resume" in log


def test_exec_jobs_do_not_save_conversation_state(kr_remote, tmp_path, monkeypatch):
    _fork, work = _repo(tmp_path)
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions").mkdir()
    (kiro / "sessions" / "x.json").write_text("x")
    job, *_ = _job(kr_remote, tmp_path, monkeypatch, "job-s2", work, lambda w: None, mode="exec",
                   runner=lambda cmd, **kw: types.SimpleNamespace(returncode=0))
    assert not (job / "kiro-state").exists()


def test_saved_state_has_a_size_limit(kr_remote, tmp_path, monkeypatch):
    kiro = _kiro(tmp_path, monkeypatch)
    (kiro / "sessions").mkdir()
    (kiro / "sessions" / "a.json").write_text("12345")
    (kiro / "sessions" / "b.json").write_text("12345")
    monkeypatch.setattr(kr_remote, "STATE_MAX_BYTES", 7)
    messages = []
    job = tmp_path / "out"
    job.mkdir()
    assert kr_remote.save_kiro_state(job, time.time() - 10, messages.append) == 1
    assert any("not saving" in m for m in messages)


def test_restore_copies_saved_state_without_overwriting_existing_files(kr_remote, tmp_path, monkeypatch):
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
    assert kr_remote.restore_kiro_state("job-prev", messages.append) == 1
    assert (kiro / "sessions" / "s1" / "history.json").read_text() == "saved"
    assert (kiro / "session-index" / "idx.json").read_text() == "live"
    assert not (kiro / "agents").exists() and not (kiro / "sessions" / "s1" / "half.json.tmp").exists()
    assert messages == ["restored 1 Kiro conversation files saved by job job-prev"]
    assert kr_remote.restore_kiro_state("job-none", messages.append) == 0


def test_a_resume_job_restores_the_conversation_before_the_agent_starts_and_saves_it_again(
        kr_remote, tmp_path, monkeypatch):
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

    job, code, log, _ = _job(kr_remote, tmp_path, monkeypatch, "job-r1", work, None, mode="resume", runner=runner)
    assert seen["history"] == "turn 1" and code == "0"
    assert (job / "kiro-state" / "sessions" / "s1" / "history.json").read_text() == "turn 1, turn 2"
    assert "restored 1 Kiro conversation files saved by job job-prev" in log


# ------------------------------------------------------------------ rebuilding the workspace on a fresh session


@pytest.fixture
def fresh_session(kr_remote, tmp_path, monkeypatch):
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

    monkeypatch.setattr(kr_remote, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(kr_remote, "REPO_CACHE", tmp_path / "repos")
    old = tmp_path / "jobs" / "job-old"
    old.mkdir()
    repo = {"slug": "a/b", "upstream": str(upstream), "fork": str(fork)}
    (old / "spec.json").write_text(json.dumps({"mode": "run", "prompt": "p", "repo": repo, "base": None}))
    (old / "workdir").write_text(str(tmp_path / "work" / "job-old"))
    return types.SimpleNamespace(old=old, base=base, wip=wip, repo=repo, workdir=tmp_path / "work" / "job-old")


def _prepare_resume(kr_remote, previous="job-old"):
    messages = []
    spec = {"mode": "resume", "resume_job": previous, "prompt": "more", "repo": {"slug": "a/b"}}
    workdir, lock = kr_remote.prepare("job-new", spec, messages.append)
    return workdir, lock, spec, messages


@posix_only
def test_resume_rebuilds_the_workspace_at_the_saved_work_when_the_session_is_gone(kr_remote, fresh_session):
    (fresh_session.old / "result.json").write_text(json.dumps({
        "status": "preserved", "branch": "agent/x-wip", "sha": fresh_session.wip,
        "start_commit": fresh_session.base}))
    workdir, lock, spec, messages = _prepare_resume(kr_remote)
    assert workdir == fresh_session.workdir and lock is None
    assert (workdir / "wip.txt").read_text() == "saved work\n"
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.wip
    assert "agent/x-wip" in spec["_restored"] and fresh_session.wip[:12] in spec["_restored"]
    assert any("rebuilt at the work saved on agent/x-wip" in m for m in messages)


@posix_only
def test_resume_falls_back_to_the_start_commit_and_then_the_default_branch(kr_remote, fresh_session):
    (fresh_session.old / "result.json").write_text(json.dumps({
        "status": "failed", "sha": "0" * 40, "head_sha": "1" * 40, "start_commit": fresh_session.base}))
    workdir, _, spec, messages = _prepare_resume(kr_remote)
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.base
    assert "started from" in spec["_restored"]

    import shutil
    shutil.rmtree(str(workdir))
    (fresh_session.old / "result.json").unlink()  # a job killed before it could save anything
    workdir, _, spec, messages = _prepare_resume(kr_remote)
    assert _git(workdir, "rev-parse", "HEAD").strip() == fresh_session.base
    assert "left no saved work" in spec["_restored"] and any("Its uncommitted work is lost" in m for m in messages)


@posix_only
def test_resume_of_a_resume_job_finds_the_repository_through_the_chain(kr_remote, fresh_session, tmp_path):
    middle = tmp_path / "jobs" / "job-mid"
    middle.mkdir()
    (middle / "spec.json").write_text(json.dumps({"mode": "resume", "resume_job": "job-old", "repo": {"slug": "a/b"}}))
    (middle / "workdir").write_text(str(fresh_session.workdir))
    (middle / "result.json").write_text(json.dumps({"sha": fresh_session.wip}))
    workdir, *_ = _prepare_resume(kr_remote, "job-mid")
    assert (workdir / "wip.txt").exists()


def test_resume_with_an_unknown_repository_is_a_workspace_gone_error(kr_remote, fresh_session):
    (fresh_session.old / "spec.json").write_text(json.dumps({"mode": "run", "repo": {"slug": "a/b"}}))
    with pytest.raises(kr_remote.JobError, match="repository is unknown") as raised:
        _prepare_resume(kr_remote)
    assert raised.value.code == 4 and raised.value.reason == "workspace-gone"


def test_resume_in_the_same_session_still_uses_the_existing_workspace(kr_remote, fresh_session):
    fresh_session.workdir.mkdir(parents=True)
    workdir, _, spec, _ = _prepare_resume(kr_remote)
    assert workdir == fresh_session.workdir and "_restored" not in spec
    assert not (kr_remote.REPO_CACHE).exists()  # nothing was fetched


@posix_only
def test_a_rebuilt_workspace_is_announced_to_the_agent(kr_remote, fresh_session, tmp_path, monkeypatch):
    seen = []
    spec = {"mode": "resume", "resume_job": "job-old", "prompt": "do more", "repo": {"slug": "a/b"}}
    monkeypatch.setattr(kr_remote.subprocess, "run", REAL_RUN)
    (fresh_session.old / "result.json").write_text(json.dumps({"sha": fresh_session.wip}))
    job = tmp_path / "jobs" / "job-rb"
    job.mkdir()
    (job / "spec.json").write_text(json.dumps(spec))
    _patch_runner(kr_remote, monkeypatch, lambda cmd, **kw: seen.append(cmd) or types.SimpleNamespace(returncode=0))
    monkeypatch.setattr(kr_remote.signal, "signal", lambda *a: None)
    monkeypatch.setenv("KR_KIRO_DIR", str(tmp_path / "kiro-x"))
    kr_remote.MARKER_DIR.mkdir(exist_ok=True)
    kr_remote.cmd_run("job-rb")
    assert seen[0][:3] == ["/app/run.sh", "resume", seen[0][2]]
    assert "was rebuilt at the saved work" in seen[0][2] and seen[0][2].endswith("Task:\ndo more")
    assert "could not be restored" in seen[0][2]  # job-old saved no conversation files
    assert (job / "exit_code").read_text() == "0"
    assert json.loads((job / "result.json").read_text())["status"] == "clean"
