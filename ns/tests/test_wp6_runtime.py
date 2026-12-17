"""WP6: job end that cannot hang, stale and held branches, safety branch and skip-worktree, size limit, resume errors."""

from __future__ import annotations

import sys
import threading
import types
from pathlib import Path

import pytest
from test_claude_runtime import _launcher
from test_durable_results import _repo, load_ns_remote  # noqa: F401 (fixture ns_remote)
from test_runtime import SCRIPT
from test_runtime import _git as _raw_git


def _git(cwd, *args):
    return _raw_git(cwd, *args).strip()


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="ns-remote runs only on the Linux microVM (fcntl)")


# ------------------------------------------------------------------ B04: the end of a job


def test_s3_client_has_short_timeouts_and_two_attempts(ns_remote, monkeypatch):
    seen = {}
    fake = types.ModuleType("boto3")
    fake.client = lambda name, **kw: seen.update(kw) or object()
    monkeypatch.setitem(sys.modules, "boto3", fake)
    monkeypatch.setattr(ns_remote, "_S3_CLIENTS", {})
    ns_remote.s3_client()
    config = seen["config"]
    assert (config.connect_timeout, config.read_timeout) == (5, 10)
    assert config.retries["max_attempts"] == 2


def test_a_stalled_shared_write_still_leaves_the_local_exit_code(ns_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "wp6-stall"
    job.mkdir(parents=True)
    release = threading.Event()
    monkeypatch.setattr(ns_remote, "SHARED_WRITE_JOIN_SECONDS", 0.3)
    monkeypatch.setattr(ns_remote, "write_atomic", lambda path, text: release.wait(30))
    messages = []
    try:
        assert ns_remote.write_exit_code(job, "wp6-stall", 5, messages.append) is False
        assert ns_remote.exit_fallback_file("wp6-stall").read_text() == "5"
        assert ns_remote.job_state("wp6-stall") == "finished:5"
        assert any("could not write exit_code" in m and "timed out" in m for m in messages)
    finally:
        release.set()


def test_the_local_exit_code_is_written_before_the_shared_one(ns_remote, tmp_path, monkeypatch):
    job = tmp_path / "jobs" / "wp6-order"
    job.mkdir(parents=True)
    order = []
    monkeypatch.setattr(
        ns_remote,
        "write_atomic",
        lambda path, text: order.append(("shared", ns_remote.exit_fallback_file("wp6-order").exists())),
    )
    assert ns_remote.write_exit_code(job, "wp6-order", 0, lambda m: None) is True
    assert order == [("shared", True)]


def test_finally_logs_saves_budget_and_orders_the_engine_record_after_exit_code():
    text = SCRIPT.read_text(encoding="utf-8")
    final = text[text.index('        finally:\n            try:\n                log("saving your work...")') :]
    assert final.index("set_shutdown_deadline(SHUTDOWN_BUDGET_SECONDS)") < final.index("save_results(")
    assert final.index("write_exit_code(d, job_id, code, log)") < final.index("put_engine_unavailable_live(")


def test_save_results_keeps_a_budget_the_caller_already_started(ns_remote, monkeypatch):
    seen = []
    monkeypatch.setattr(ns_remote, "_save_results", lambda *a, **k: seen.append(ns_remote._shutdown_deadline))
    ns_remote.set_shutdown_deadline(5)
    outer = ns_remote._shutdown_deadline
    ns_remote.save_results(None, "j", {}, None, "", None, 0, 0.0, lambda m: None)
    assert seen == [outer] and ns_remote._shutdown_deadline == outer
    ns_remote.set_shutdown_deadline(None)
    ns_remote.save_results(None, "j", {}, None, "", None, 0, 0.0, lambda m: None)
    assert seen[1] is not None and ns_remote._shutdown_deadline is None


# ------------------------------------------------------------------ B08: stale and held branches


def _cache(tmp_path):
    fork, _work = _repo(tmp_path)
    cache = tmp_path / "c.git"
    _git(tmp_path, "init", "--bare", "-q", str(cache))
    _git(cache, "remote", "add", "origin", str(fork))
    _git(cache, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
    return fork, cache


def test_a_recent_job_branch_with_nothing_unpushed_is_dropped(ns_remote, tmp_path, monkeypatch):
    _fork, cache = _cache(tmp_path)
    _git(cache, "branch", "agent/shipped", "origin/main")  # on no remote, but no commit of its own
    jobs = tmp_path / "jobs2"
    (jobs / "j1").mkdir(parents=True)
    (jobs / "j1" / "result.json").write_text('{"branch": "agent/shipped"}')
    monkeypatch.setattr(ns_remote, "JOBS_DIR", jobs)
    ns_remote.drop_stale_branches(cache, lambda m: None)
    assert "agent/shipped" not in _git(cache, "branch", "--format=%(refname:short)")


def test_a_finished_jobs_worktree_is_detached_for_the_new_job(ns_remote, tmp_path, monkeypatch):
    _fork, cache = _cache(tmp_path)
    root = tmp_path / "work"
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(ns_remote, "WORK_ROOT", root)
    old, busy = root / "wp6-old", root / "wp6-busy"
    _git(cache, "worktree", "add", "-b", "agent/x", str(old), "origin/main")
    _git(cache, "worktree", "add", "-b", "agent/y", str(busy), "origin/main")
    monkeypatch.setattr(ns_remote, "job_state", lambda job: "running" if job == "wp6-busy" else "finished:0")
    messages = []
    ns_remote.release_branch_holders(cache, "agent/x", messages.append)
    ns_remote.release_branch_holders(cache, "agent/y", messages.append)
    assert _git(old, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"  # detached
    assert _git(busy, "rev-parse", "--abbrev-ref", "HEAD") == "agent/y"  # a running job keeps its branch
    assert len(messages) == 1
    new = root / "wp6-new"
    _git(cache, "worktree", "add", "--detach", str(new), "origin/main")
    _git(new, "checkout", "agent/x")  # failed before: "already used by worktree"


# ------------------------------------------------------------------ B18: skip-worktree files


def test_safety_commit_keeps_files_marked_skip_worktree(ns_remote, tmp_path):
    _fork, work = _repo(tmp_path)
    (work / ".kiro" / "settings").mkdir(parents=True)
    (work / ".kiro" / "settings" / "mcp.json").write_text("{}")
    _git(work, "add", ".kiro")
    _git(work, "commit", "-q", "-m", "config")
    head = _git(work, "rev-parse", "HEAD")
    _git(work, "update-index", "--skip-worktree", ".kiro/settings/mcp.json")
    (work / ".kiro" / "settings" / "mcp.json").unlink()  # run.sh moves it away
    (work / "a.txt").write_text("two\n")
    sha = ns_remote.safety_commit(work, "wp6-skip", head)
    changes = _git(work, "diff", "--name-status", head, sha)
    assert changes == "M\ta.txt"


# ------------------------------------------------------------------ B19: size limit, resume errors, notes link


def test_validate_spec_rejects_a_prompt_over_the_limit_with_a_clear_message(ns_remote):
    spec = {"mode": "run", "prompt": "x" * 90_000, "repo": {"slug": "a/b", "upstream": "https://github.com/a/b"}}
    with pytest.raises(ns_remote.JobError, match=r"prompt is 87 KB, over the limit.*project notes"):
        ns_remote.validate_spec(spec)
    spec["prompt"] = "x" * 70_000
    ns_remote.validate_spec(spec)
    with pytest.raises(ns_remote.JobError, match="command is"):
        ns_remote.validate_spec({"mode": "exec", "command": "x" * 101_000})


def test_resume_says_no_such_job_or_never_started(ns_remote, tmp_path):
    spec = {"mode": "resume", "resume_job": "wp6-missing", "prompt": "p"}
    with pytest.raises(ns_remote.JobError, match="no such job: wp6-missing"):
        ns_remote.prepare("wp6-new", spec, lambda m: None)
    (ns_remote.JOBS_DIR / "wp6-empty").mkdir(parents=True)
    spec["resume_job"] = "wp6-empty"
    with pytest.raises(ns_remote.JobError, match="never started a workspace"):
        ns_remote.prepare("wp6-new", spec, lambda m: None)


def test_run_sh_notes_follow_a_link_inside_the_repo_but_not_outside(tmp_path):
    run = _launcher(
        tmp_path,
        'echo "claude: $*"\nf=""; while [ $# -gt 0 ]; do [ "$1" = --append-system-prompt-file ] && f="$2"; shift; done\ncat "$f"\n',
    )
    work = Path(run.base_env["KIRO_WORKDIR"])
    (work / "AGENTS.md").write_text("INSIDE-NOTES\n")
    (work / "CLAUDE.md").symlink_to("AGENTS.md")
    outside = tmp_path / "secret.md"
    outside.write_text("OUTSIDE-SECRET\n")
    (work / ".claude").mkdir()
    (work / ".claude" / "CLAUDE.md").symlink_to(outside)
    result = run("--engine", "claude", "chat", "go")
    assert result.returncode == 0, result.stderr
    assert '<repository-notes file="CLAUDE.md">' in result.stdout and "INSIDE-NOTES" in result.stdout
    assert "OUTSIDE-SECRET" not in result.stdout


def test_agent_md_names_nightshift_and_ns():
    text = (SCRIPT.parent / "steering" / "agent.md").read_text(encoding="utf-8")
    assert "`ns run`" in text and "Nightshift" in text
    assert "`ns run`" not in text and "ns sets aside" not in text
