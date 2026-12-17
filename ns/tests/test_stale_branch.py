"""A new job must not inherit a branch or remote-tracking ref that an earlier job left in the shared cache."""

from __future__ import annotations

import subprocess
import sys

import pytest
from test_runtime import ns_remote  # noqa: F401  (fixture that loads kiro/ns-remote)

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote is Linux VM code")


def g(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=str(cwd),
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repos(tmp_path):
    fork = tmp_path / "fork.git"
    seed = tmp_path / "seed"
    g("init", "--bare", "-b", "main", str(fork), cwd=tmp_path)
    g("init", "-b", "main", str(seed), cwd=tmp_path)
    (seed / "a").write_text("1")
    g("add", "a", cwd=seed)
    g("commit", "-m", "base", cwd=seed)
    g("push", str(fork), "main", cwd=seed)
    return fork, seed


def run_job(rem, cache_dir, fork, job):
    cache = cache_dir / "c.git"
    if not cache.exists():
        g("init", "--bare", str(cache), cwd=cache_dir)
        g("remote", "add", "origin", str(fork), cwd=cache)
    assert rem.fetch(cache, "origin", lambda m: None)
    rem.drop_stale_branches(cache, lambda m: None)
    wd = cache_dir / job
    rem.add_worktree(cache, wd, "refs/remotes/origin/main")
    return cache, wd


@linux_only
def test_stale_local_branch_does_not_break_checkout(ns_remote, tmp_path, repos):  # noqa: F811
    fork, _ = repos
    cache, wd1 = run_job(ns_remote, tmp_path, fork, "job1")
    g("checkout", "-b", "agent/live-gen-a", cwd=wd1)
    g("push", "origin", "agent/live-gen-a", cwd=wd1)
    # the job ends, its worktree is removed, and the fork deletes the branch
    g("worktree", "remove", "--force", str(wd1), cwd=cache)
    g("update-ref", "-d", "refs/heads/agent/live-gen-a", cwd=fork)
    cache, wd2 = run_job(ns_remote, tmp_path, fork, "job2")
    assert "agent/live-gen-a" not in g("branch", "--format=%(refname:short)", cwd=cache)
    g("checkout", "-b", "agent/live-gen-a", cwd=wd2)  # failed before: "already exists"
    assert "checkout: moving from" in g("reflog", "show", "--format=%gs", "HEAD", cwd=wd2)


@linux_only
def test_unpushed_commits_saved_and_live_branch_kept(ns_remote, tmp_path, repos):  # noqa: F811
    fork, _ = repos
    cache, wd1 = run_job(ns_remote, tmp_path, fork, "job1")
    g("checkout", "-b", "agent/lost", cwd=wd1)
    (wd1 / "b").write_text("x")
    g("add", "b", cwd=wd1)
    g("commit", "-m", "unpushed", cwd=wd1)
    sha = g("rev-parse", "HEAD", cwd=wd1)
    wd_live = tmp_path / "live"
    g("worktree", "add", "-b", "agent/running", str(wd_live), "origin/main", cwd=cache)
    g("checkout", "--detach", cwd=wd1)  # job1 no longer holds agent/lost
    run_job(ns_remote, tmp_path, fork, "job2")
    branches = g("branch", "--format=%(refname:short)", cwd=cache).split()
    assert "agent/lost" not in branches
    assert "agent/running" in branches  # checked out by a live worktree
    assert g("rev-parse", f"refs/ns/saved/agent/lost-{sha[:12]}", cwd=cache) == sha


@linux_only
def test_job_repositories_are_a_union_registered_before_the_first_git_call(
        ns_remote, tmp_path, monkeypatch):  # noqa: F811
    # Several jobs share one microVM and the helper reads one allow-list: ns-remote adds each job's
    # repositories (never replaces the list) before ensure_cache touches git.
    target = tmp_path / "ns-job" / "repos"
    target.parent.mkdir()
    monkeypatch.setattr(ns_remote, "JOB_REPOS_FILE", target)
    ns_remote.allow_job_repos(["Org/Tool", "https://github.com/Me/Fork.git", "not a slug", None])
    ns_remote.allow_job_repos(["other/job", "org/tool"])
    assert target.read_text() == "me/fork\norg/tool\nother/job\n"
    monkeypatch.setattr(ns_remote, "REPO_CACHE", tmp_path / "cache")
    ns_remote.ensure_cache("Third/Repo", {"origin": "https://github.com/Third/Fork"}, lambda m: None)
    assert {"third/repo", "third/fork"} <= set(target.read_text().split())


@linux_only
def test_missing_job_folder_is_created_0755(ns_remote, tmp_path, monkeypatch):  # noqa: F811
    target = tmp_path / "run" / "ns-job" / "repos"
    monkeypatch.setattr(ns_remote, "JOB_REPOS_FILE", target)
    assert ns_remote.allow_job_repos(["Org/Tool"]) is True
    assert target.read_text() == "org/tool\n"
    assert (target.parent.stat().st_mode & 0o777) == 0o755


@linux_only
def test_unwritable_allow_list_fails_the_fetch_with_a_clear_error(ns_remote, tmp_path, monkeypatch):  # noqa: F811
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, so the folder cannot be made")
    monkeypatch.setattr(ns_remote, "JOB_REPOS_FILE", blocker / "ns-job" / "repos")
    logs = []
    assert ns_remote.allow_job_repos(["org/tool"], logs.append) is False
    assert "allow-list" in logs[0] and "could not be written" in logs[0]
    monkeypatch.setattr(ns_remote, "REPO_CACHE", tmp_path / "cache")
    cache = ns_remote.ensure_cache("org/tool", {"origin": str(tmp_path / "nowhere.git")}, logs.append)
    monkeypatch.setattr(ns_remote, "FETCH_BACKOFF_SECONDS", ())
    with pytest.raises(ns_remote.JobError, match="allow-list"):
        ns_remote.fetch(cache, "origin", logs.append)


@linux_only
def test_a_branch_named_by_a_recent_job_is_kept(ns_remote, tmp_path, monkeypatch, repos):  # noqa: F811
    fork, _ = repos
    cache, wd = run_job(ns_remote, tmp_path, fork, "job1")
    g("checkout", "-b", "agent/recent", cwd=wd)
    (wd / "b").write_text("x")
    g("add", "b", cwd=wd)
    g("commit", "-m", "wip", cwd=wd)
    g("checkout", "--detach", cwd=wd)
    g("worktree", "remove", "--force", str(wd), cwd=cache)
    jobs = tmp_path / "jobs"
    (jobs / "j1").mkdir(parents=True)
    (jobs / "j1" / "result.json").write_text('{"branch": "agent/recent"}')
    monkeypatch.setattr(ns_remote, "JOBS_DIR", jobs)
    ns_remote.drop_stale_branches(cache, lambda m: None)
    assert "agent/recent" in g("branch", "--format=%(refname:short)", cwd=cache)
