"""Merger and main of merge_remote.py (the VM merge job) against local bare repositories."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from nightshift import merge_remote as mr

ENV = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]


def g(cwd, *args):
    return subprocess.run(["git", *ENV, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write_commit(cwd, name, content=None, message=None):
    (cwd / name).write_text(content if content is not None else name)
    g(cwd, "add", name)
    g(cwd, "commit", "-m", message or name)


def heads(bare):
    out = g(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split())


@pytest.fixture
def job(tmp_path, monkeypatch):
    """A bare fork with main, and a clone of it (the job's working directory)."""
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@example.com"}.items():
        monkeypatch.setenv(key, value)
    fork, clone = tmp_path / "fork.git", tmp_path / "clone"
    g(tmp_path, "init", "--bare", "-b", "main", str(fork))
    g(tmp_path, "clone", str(fork), str(clone))
    g(clone, "checkout", "-b", "main")
    write_commit(clone, "base")
    g(clone, "push", "origin", "main")
    monkeypatch.chdir(clone)

    def branch(name, filename, content=None):
        g(clone, "checkout", "-q", "-b", "tmp-" + name.replace("/", "-"), "main")
        write_commit(clone, filename, content)
        g(clone, "push", "-q", "origin", "HEAD:refs/heads/" + name)
        g(clone, "checkout", "-q", "main")

    def run(capsys, *argv):
        code = mr.main(["--remote", str(fork), *argv])
        return code, mr.parse_result(capsys.readouterr().out)

    return SimpleNamespace(fork=fork, clone=clone, branch=branch, run=run)


def test_merges_in_order_and_pushes_the_integration_branch(job, capsys):
    job.branch("agent/a", "a.txt")
    job.branch("agent/b", "b.txt")
    code, result = job.run(capsys, "--into", "agent/integration-t1", "agent/*")
    assert code == 0
    assert result["status"] == "ok" and result["pushed"] is True
    assert sorted(result["merged"]) == ["agent/a", "agent/b"] and sorted(result["order"]) == result["order"]
    assert "agent/integration-t1" in heads(job.fork)
    tree = g(job.fork, "ls-tree", "--name-only", "agent/integration-t1").split()
    assert {"a.txt", "b.txt", "base"} <= set(tree)


def test_conflict_exits_7_and_pushes_nothing(job, capsys):
    job.branch("agent/a", "same.txt", "one\n")
    job.branch("agent/b", "same.txt", "two\n")
    code, result = job.run(capsys, "--into", "agent/integration-t2", "agent/a", "agent/b")
    assert code == mr.EXIT_CONFLICTS
    assert result["status"] == "conflicts" and result["pushed"] is False
    assert len(result["conflicted"]) == 1 and result["conflicted"][0]["files"] == ["same.txt"]
    assert "agent/integration-t2" not in heads(job.fork)


def test_push_partial_pushes_despite_conflict(job, capsys):
    job.branch("agent/a", "same.txt", "one\n")
    job.branch("agent/b", "same.txt", "two\n")
    code, result = job.run(capsys, "--into", "agent/integration-t3", "--push-partial", "agent/a", "agent/b")
    assert code == mr.EXIT_CONFLICTS and result["pushed"] is True
    assert "agent/integration-t3" in heads(job.fork)


def test_failing_test_exits_9_and_pushes_nothing(job, capsys):
    job.branch("agent/a", "a.txt")
    code, result = job.run(capsys, "--into", "agent/integration-t4", "--test", "exit 3", "agent/a")
    assert code == mr.EXIT_TESTS
    assert result["status"] == "tests-failed" and result["test_exit"] == 3 and result["pushed"] is False
    assert "agent/integration-t4" not in heads(job.fork)


def test_passing_test_pushes(job, capsys):
    job.branch("agent/a", "a.txt")
    code, result = job.run(capsys, "--into", "agent/integration-t5", "--test", "test -f a.txt", "agent/a")
    assert code == 0 and result["test_exit"] == 0 and result["pushed"] is True


def test_existing_into_is_refused_with_exit_2(job, capsys):
    job.branch("agent/a", "a.txt")
    job.branch("agent/integration-t6", "x.txt")
    code, result = job.run(capsys, "--into", "agent/integration-t6", "agent/a")
    assert code == mr.EXIT_ERROR == 2
    assert result["status"] == "error" and "already exists" in result["error"]
    assert result["pushed"] is False


def test_refused_push_is_an_error_and_not_reported_as_pushed(job, capsys):
    job.branch("agent/a", "a.txt")
    hook = job.fork / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no pushes today' >&2\nexit 1\n")
    hook.chmod(0o755)
    code, result = job.run(capsys, "--into", "agent/integration-t7", "agent/a")
    assert code == mr.EXIT_ERROR
    assert result["pushed"] is False and "no pushes today" in result["error"]
    assert "agent/integration-t7" not in heads(job.fork)


def test_glob_skips_integration_branches_but_naming_one_merges_it(job, capsys):
    job.branch("agent/a", "a.txt")
    job.branch("agent/integration-old", "old.txt")
    code, result = job.run(capsys, "--into", "agent/integration-t8", "agent/*")
    assert code == 0 and result["merged"] == ["agent/a"]
    assert {"branch": "agent/integration-old",
            "reason": "an integration branch; name it explicitly to merge it"} in result["skipped"]
    code, result = job.run(capsys, "--into", "agent/integration-t9", "agent/a", "agent/integration-old")
    assert code == 0 and sorted(result["merged"]) == ["agent/a", "agent/integration-old"]


def test_branch_already_in_base_is_skipped_and_nothing_to_merge_fails(job, capsys):
    job.branch("agent/a", "a.txt")
    g(job.clone, "fetch", "-q", "origin", "agent/a")
    g(job.clone, "merge", "-q", "--ff-only", "FETCH_HEAD")
    g(job.clone, "push", "-q", "origin", "main")
    code, result = job.run(capsys, "--into", "agent/integration-t10", "agent/a")
    assert code == mr.EXIT_ERROR and "nothing to merge" in result["error"]
    assert {"branch": "agent/a", "reason": "already in main"} in result["skipped"]


def test_named_missing_branch_fails(job, capsys):
    code, result = job.run(capsys, "--into", "agent/integration-t11", "agent/nope")
    assert code == mr.EXIT_ERROR and "not found on the fork" in result["error"]


def test_bad_into_is_refused_before_touching_the_fork(job, capsys):
    job.branch("agent/a", "a.txt")
    code, result = job.run(capsys, "--into", "main", "agent/a")
    assert code == mr.EXIT_ERROR and "--into must be" in result["error"]
