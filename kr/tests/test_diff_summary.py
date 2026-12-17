"""kr-remote: the diff summary in result.json (what the job committed), read by ns office."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote imports fcntl")


def load():
    loader = importlib.machinery.SourceFileLoader("kr_remote_diff", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_diff", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def git(cwd, *args):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                           *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "a.txt").write_text("one\ntwo\nthree\n")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "start")
    return work


@linux_only
def test_diff_summary_counts_files_lines_commits_and_names_the_newest_commit(repo):
    mod = load()
    start = git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("one\nTWO\nthree\nfour\n")  # +2 -1
    (repo / "b.txt").write_text("x\ny\n")  # +2
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "feat: First change")
    (repo / "blob.bin").write_bytes(bytes(range(256)) * 4)  # binary: a file, no lines
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "feat: Add a binary file\n\nbody text")
    got = mod.diff_summary(repo, start)
    assert got == {"files": 3, "added": 4, "deleted": 1, "commits": 2, "subject": "feat: Add a binary file"}


@linux_only
def test_diff_summary_is_none_when_nothing_was_committed_or_git_cannot_say(repo):
    mod = load()
    start = git(repo, "rev-parse", "HEAD")
    (repo / "a.txt").write_text("changed but not committed\n")
    assert mod.diff_summary(repo, start) is None  # uncommitted work is the safety branch's business
    assert mod.diff_summary(repo, "0" * 40) is None
    assert mod.diff_summary(repo.parent / "missing", start) is None


@linux_only
def test_diff_summary_cuts_a_very_long_subject(repo):
    mod = load()
    start = git(repo, "rev-parse", "HEAD")
    (repo / "c.txt").write_text("c\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "s" * 400)
    assert len(mod.diff_summary(repo, start)["subject"]) == 120


@linux_only
def test_result_json_gets_the_diff_and_the_job_times(repo, tmp_path):
    mod = load()
    start = git(repo, "rev-parse", "HEAD")
    (repo / "n.txt").write_text("n\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "feat: Add n")
    folder = tmp_path / "job"
    folder.mkdir()
    began = time.time() - 90
    mod._save_results(folder, "j20261207-120000-abcdef", {"mode": "exec"}, repo, start, [], 0, began, lambda *_: None,
                      None, None)
    record = json.loads((folder / "result.json").read_text())
    assert record["diff"] == {"files": 1, "added": 1, "deleted": 0, "commits": 1, "subject": "feat: Add n"}
    assert record["began_at"] == int(began) and 85 <= record["ended_at"] - record["began_at"] <= 100


@linux_only
def test_result_json_has_no_diff_key_when_the_job_committed_nothing(repo, tmp_path):
    mod = load()
    start = git(repo, "rev-parse", "HEAD")
    folder = tmp_path / "job"
    folder.mkdir()
    mod._save_results(folder, "j20261207-120000-abcdef", {"mode": "exec"}, repo, start, [], 0, time.time(),
                      lambda *_: None, None, None)
    record = json.loads((folder / "result.json").read_text())
    assert "diff" not in record and "ended_at" in record


@linux_only
def test_log_counts_count_tools_subagents_and_guard_blocks_over_the_whole_log(tmp_path):
    mod = load()
    log = tmp_path / "output.log"
    log.write_text("[kr] start\n[tool] read\n[tool] status ok\n[tool] Sub-agent: explore\n"
                   "kr-guard BLOCKED: git push to main\nHint: push your own branch\n[tool] write\n"
                   "kr-guard BLOCKED: git push to main\nHint: push your own branch\nkr-guard BLOCKED: eval is blocked\n"
                   + "x" * 200000 + "\n[tool] after a long line\n[tool] last, no newline")
    got = mod.log_counts(log)
    assert (got["tools"], got["subagents"], got["blocked"], got["truncated"]) == (4, 1, 3, False)
    assert got["guard"] == [{"msg": "git push to main", "hint": "push your own branch", "count": 2},
                            {"msg": "eval is blocked", "hint": "", "count": 1}]
    assert mod.log_counts(tmp_path / "missing.log") is None


@linux_only
def test_log_counts_stop_at_the_byte_cap_and_say_so(tmp_path, monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "COUNT_MAX_BYTES", 100)
    log = tmp_path / "output.log"
    log.write_text("[tool] a\n" * 50)
    got = mod.log_counts(log)
    assert got["truncated"] is True and 0 < got["tools"] < 50


@linux_only
def test_log_counts_keep_at_most_ten_kinds_of_guard_message(tmp_path):
    mod = load()
    log = tmp_path / "output.log"
    log.write_text("".join(f"kr-guard BLOCKED: rule {n}\n" for n in range(15)))
    got = mod.log_counts(log)
    assert got["blocked"] == 15 and len(got["guard"]) == 10
