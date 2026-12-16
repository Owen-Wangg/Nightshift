"""Speed of the job start and end paths in kr-remote: concurrent fetches, the push check without GitHub, zombie-only
process groups, a short grace for leftovers, one S3 client, and the scrub anchors."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import test_runtime

kr_remote = test_runtime.kr_remote  # the fixture that loads kiro/kr-remote
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")

RUN_SH = Path(__file__).resolve().parents[2] / "kiro" / "run.sh"


def g(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=str(cwd),
                          capture_output=True, text=True, check=True).stdout.strip()


# ── (1) concurrent fetches ───────────────────────────────────

@linux_only
def test_fetches_of_different_urls_run_at_the_same_time(kr_remote, tmp_path):
    both_started = threading.Barrier(2, timeout=5)  # a sequential run never gets the second party there
    seen = []

    def fake_fetch(cache, remote, log, required=True, error=None, fork="", refspecs=()):
        both_started.wait()
        seen.append(remote)
        return True

    kr_remote.fetch = fake_fetch
    fetched, errors = kr_remote.fetch_both(tmp_path, {"upstream": "https://github.com/a/b", "origin": "https://github.com/c/b"},
                                           lambda m: None)
    assert fetched is True and errors == []
    assert sorted(seen) == ["origin", "upstream"]


@linux_only
def test_upstream_error_is_raised_after_both_fetches_finished(kr_remote, tmp_path):
    done = []

    def fake_fetch(cache, remote, log, required=True, error=None, fork="", refspecs=()):
        time.sleep(0.05)
        done.append(remote)
        if remote == "upstream":
            raise kr_remote.JobError("could not fetch upstream: nope", reason="fetch-failed")
        if error is not None:
            error.append("origin broke")
        return False

    kr_remote.fetch = fake_fetch
    with pytest.raises(kr_remote.JobError) as caught:
        kr_remote.fetch_both(tmp_path, {"upstream": "u", "origin": "o"}, lambda m: None)
    assert caught.value.reason == "fetch-failed" and "upstream" in str(caught.value)
    assert sorted(done) == ["origin", "upstream"]


@linux_only
def test_origin_failure_is_returned_with_its_errors(kr_remote, tmp_path):
    def fake_fetch(cache, remote, log, required=True, error=None, fork="", refspecs=()):
        if remote == "origin":
            error.append("fork gone")
            return False
        return True

    kr_remote.fetch = fake_fetch
    assert kr_remote.fetch_both(tmp_path, {"upstream": "u", "origin": "o"}, lambda m: None) == (False, ["fork gone"])


@linux_only
def test_same_url_fetches_once_and_fills_both_remotes(kr_remote, tmp_path):
    url = tmp_path / "up.git"
    seed = tmp_path / "seed"
    g("init", "--bare", "-b", "main", str(url), cwd=tmp_path)
    g("init", "-b", "main", str(seed), cwd=tmp_path)
    (seed / "a").write_text("1")
    g("add", "a", cwd=seed)
    g("commit", "-m", "base", cwd=seed)
    g("push", str(url), "main", cwd=seed)
    cache = tmp_path / "c.git"
    g("init", "--bare", str(cache), cwd=tmp_path)
    g("remote", "add", "upstream", str(url), cwd=cache)
    g("remote", "add", "origin", str(url), cwd=cache)
    calls = []
    real = kr_remote.fetch

    def counting(cache_, remote, *a, **k):
        calls.append(remote)
        return real(cache_, remote, *a, **k)

    kr_remote.fetch = counting
    fetched, _ = kr_remote.fetch_both(cache, {"upstream": str(url), "origin": str(url)}, lambda m: None)
    assert fetched is True and calls == ["upstream"]
    sha = g("rev-parse", "main", cwd=seed)
    assert g("rev-parse", "refs/remotes/upstream/main", cwd=cache) == sha
    assert g("rev-parse", "refs/remotes/origin/main", cwd=cache) == sha


@linux_only
def test_github_fetch_flag_needs_github_urls_and_a_reachable_origin(kr_remote):
    github = {"upstream": "https://github.com/a/b", "origin": "https://github.com/c/b"}
    kr_remote._note_github_fetch(github, True)
    assert kr_remote.GITHUB_FETCH_OK is True
    kr_remote._note_github_fetch(github, False)
    assert kr_remote.GITHUB_FETCH_OK is False
    kr_remote._note_github_fetch({"upstream": "/tmp/x.git", "origin": "/tmp/x.git"}, True)
    assert kr_remote.GITHUB_FETCH_OK is False


# ── (2) run.sh does not hold the engine back for the check ───

def test_run_sh_defers_the_github_check_only_after_a_good_fetch():
    text = RUN_SH.read_text(encoding="utf-8")
    assert 'KR_GITHUB_FETCH_OK:-}" = 1' in text
    # the old blocking join stays for every other case, with its exit code
    assert 'wait "$GH_PID" || gh_rc=$?' in text and 'exit "$gh_rc"' in text
    assert "api.github.com/user" in text  # the expiry check itself is still there


# ── (3) push check without ls-remote ─────────────────────────

@pytest.fixture
def pushed_repo(tmp_path):
    origin = tmp_path / "origin.git"
    g("init", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    wd = tmp_path / "wd"
    g("clone", str(origin), str(wd), cwd=tmp_path)
    g("checkout", "-b", "main", cwd=wd)
    (wd / "a").write_text("1")
    g("add", "a", cwd=wd)
    g("commit", "-m", "base", cwd=wd)
    g("push", "origin", "main", cwd=wd)
    return wd, g("rev-parse", "HEAD", cwd=wd)


def _commit(wd, name="b"):
    (wd / name).write_text("x")
    g("add", name, cwd=wd)
    g("commit", "-m", name, cwd=wd)


def _watch_ls_remote(kr_remote):
    calls = []
    real = kr_remote.git_read

    def spy(*args, **kwargs):
        if args and args[0] == "ls-remote":
            calls.append(args)
        return real(*args, **kwargs)

    kr_remote.git_read = spy
    return calls


@linux_only
def test_pushed_agent_branch_is_not_checked_on_github(kr_remote, pushed_repo):
    wd, start = pushed_repo
    g("checkout", "-b", "agent/done", cwd=wd)
    _commit(wd)
    g("push", "origin", "agent/done", cwd=wd)
    calls = _watch_ls_remote(kr_remote)
    logs = []
    assert kr_remote.unpushed_work(wd, start, logs.append) == []
    assert calls == []


@linux_only
def test_commit_after_the_push_still_asks_origin_and_is_reported(kr_remote, pushed_repo):
    wd, start = pushed_repo
    g("checkout", "-b", "agent/late", cwd=wd)
    _commit(wd)
    g("push", "origin", "agent/late", cwd=wd)
    _commit(wd, "c")  # tracking ref is now behind the tip
    calls = _watch_ls_remote(kr_remote)
    assert kr_remote.unpushed_work(wd, start, lambda m: None) == ["agent/late"]
    assert len(calls) == 1


@linux_only
def test_unpushed_agent_branch_is_reported(kr_remote, pushed_repo):
    wd, start = pushed_repo
    g("checkout", "-b", "agent/never", cwd=wd)
    _commit(wd)
    calls = _watch_ls_remote(kr_remote)
    assert kr_remote.unpushed_work(wd, start, lambda m: None) == ["agent/never"]
    assert len(calls) == 1


@linux_only
def test_other_branches_keep_the_ls_remote_check(kr_remote, pushed_repo):
    wd, start = pushed_repo
    g("checkout", "-b", "feature/x", cwd=wd)
    _commit(wd)
    g("push", "origin", "feature/x", cwd=wd)
    calls = _watch_ls_remote(kr_remote)
    assert kr_remote.unpushed_work(wd, start, lambda m: None) == []
    assert len(calls) == 1


@linux_only
def test_tracking_ref_that_differs_from_the_tip_is_not_trusted(kr_remote, pushed_repo):
    wd, start = pushed_repo
    g("checkout", "-b", "agent/forged", cwd=wd)
    _commit(wd)
    g("update-ref", "refs/remotes/origin/agent/forged", start, cwd=wd)  # points elsewhere
    calls = _watch_ls_remote(kr_remote)
    assert kr_remote.unpushed_work(wd, start, lambda m: None) == ["agent/forged"]
    assert len(calls) == 1


# ── (4) zombies, (5) leftovers ───────────────────────────────

@linux_only
def test_group_of_a_zombie_leader_counts_as_empty_and_a_live_one_does_not(kr_remote):
    dead = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    live = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:  # not poll()ed: it stays a zombie until reaped
            if kr_remote.group_has_only_zombies(dead.pid):
                break
            time.sleep(0.02)
        assert kr_remote.group_has_only_zombies(dead.pid) is True
        assert kr_remote.group_has_only_zombies(live.pid) is False
    finally:
        live.kill()
        live.wait()
        dead.wait()


@linux_only
def test_kill_process_group_does_not_wait_the_grace_for_zombies(kr_remote, monkeypatch):
    proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    real_killpg = kr_remote.os.killpg

    def fake_killpg(pgid, sig):
        if sig == 0:
            return None  # the group "still exists" (a zombie that PID 1 has not reaped)
        return real_killpg(pgid, sig)

    monkeypatch.setattr(kr_remote.os, "killpg", fake_killpg)
    monkeypatch.setattr(kr_remote, "group_has_only_zombies", lambda pgid: True)
    began = time.monotonic()
    kr_remote.kill_process_group(proc, grace=5)
    assert time.monotonic() - began < 2
    proc.wait()


@linux_only
def test_kill_process_group_still_waits_while_a_live_process_remains(kr_remote, monkeypatch):
    proc = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 30"], start_new_session=True)
    time.sleep(0.2)
    began = time.monotonic()
    kr_remote.kill_process_group(proc, grace=0.5)
    took = time.monotonic() - began
    assert 0.4 <= took < 3  # waited the grace, then SIGKILL
    assert proc.poll() is not None


@linux_only
def test_leftovers_after_the_engine_exit_get_the_short_grace(kr_remote, monkeypatch):
    graces = []
    real = kr_remote.kill_process_group
    monkeypatch.setattr(kr_remote, "kill_process_group",
                        lambda proc, grace=kr_remote.KILL_GRACE_SECONDS: (graces.append(grace), real(proc, grace))[1])
    began = time.monotonic()
    code = kr_remote.run_job_process(["sh", "-c", "(trap '' TERM; sleep 30) </dev/null >/dev/null 2>&1 & exit 3"],
                                     timeout=20)
    assert code == 3
    assert graces == [kr_remote.LEFTOVER_GRACE_SECONDS] == [0.5]
    assert time.monotonic() - began < 3


# ── (6) one S3 client ────────────────────────────────────────

@linux_only
def test_final_puts_share_one_s3_client(kr_remote, monkeypatch, tmp_path):
    made = []
    puts = []

    class Client:
        def put_object(self, **kwargs):
            puts.append(kwargs["Key"])

    class FakeBoto3:
        @staticmethod
        def client(name, region_name=None, config=None):
            made.append((name, region_name))
            return Client()

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    monkeypatch.setattr(kr_remote, "_S3_CLIENTS", {})
    monkeypatch.setenv("KR_BUCKET", "b")
    monkeypatch.setenv("KR_DEVELOPER", "dev")  # the live keys need it; CI runners do not set it
    monkeypatch.setenv("AWS_REGION", "ca-central-1")
    monkeypatch.setattr(kr_remote, "read_log_tail", lambda job, limit: (b"hello", 5))
    assert kr_remote.put_output_final_live("j1") is True
    assert kr_remote.put_exit_code_live("j1", 0) is True
    assert kr_remote.put_exit_code_live("j2", 1) is True
    assert len(puts) == 3
    assert made == [("s3", "ca-central-1")]


# ── (7) scrub anchors ────────────────────────────────────────

SAMPLES = {  # one real-looking secret per pattern
    0: b"-----BEGIN RSA PRIVATE KEY-----",
    1: b"AKIA" + b"A" * 16,
    2: b"ghp_" + b"a" * 36,
    3: b"xoxb-1234567890-abc",
    4: b"sk_live_" + b"a" * 16,
    5: b"AIza" + b"a" * 35,
    6: b"glpat-" + b"a" * 20,
}


@linux_only
def test_every_scrub_pattern_has_anchors_that_its_matches_contain(kr_remote):
    import re

    patterns = list(kr_remote.SAFETY_TOKEN_PATTERNS) + [kr_remote._KSK_PATTERN]
    assert set(kr_remote.SCRUB_ANCHORS) == set(patterns)  # a pattern without anchors fails here
    assert all(anchors for anchors in kr_remote.SCRUB_ANCHORS.values())
    samples = dict(SAMPLES)
    samples[len(kr_remote.SAFETY_TOKEN_PATTERNS)] = b"ksk_abcdefgh12"
    assert len(samples) == len(patterns), "add a sample for the new pattern"
    for index, pattern in enumerate(patterns):
        sample = samples[index]
        assert re.search(pattern, b" " + sample + b" "), f"sample {index} does not match its pattern"
        assert any(anchor in sample for anchor in kr_remote.SCRUB_ANCHORS[pattern]), f"pattern {index}: no anchor"


@linux_only
def test_scrub_skips_the_regex_pass_without_an_anchor(kr_remote, monkeypatch):
    class Boom:
        def sub(self, *a):
            raise AssertionError("regex pass ran")

    monkeypatch.setattr(kr_remote, "_SCRUB_RE", Boom())
    data = b"plain log line\n" * 1000
    assert kr_remote.scrub_bytes(data) is data


@linux_only
def test_scrub_still_redacts_every_kind_of_secret(kr_remote, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    samples = list(SAMPLES.values()) + [b"ksk_abcdefgh12"]
    for sample in samples:
        out = kr_remote.scrub_bytes(b"before " + sample + b" after")
        assert out == b"before [redacted] after", sample


@linux_only
def test_scrub_still_replaces_the_environment_values(kr_remote, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "plainsecretvalue")
    assert kr_remote.scrub_bytes(b"x plainsecretvalue y") == b"x [redacted] y"
