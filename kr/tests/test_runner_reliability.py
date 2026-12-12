"""kiro/kr-remote reliability: safe throttle retries, the worktree start race, and the job time-limit warning."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import types

import pytest
import test_runtime
from test_throttle_retry import _drive

from kiro_remote import commands as c

kr_remote = test_runtime.kr_remote

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=str(cwd), check=True,
                   capture_output=True)


@pytest.fixture
def bare(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q", "-b", "main")
    (src / "a.txt").write_text("a")
    _git(src, "add", ".")
    _git(src, "commit", "-qm", "init")
    cache = tmp_path / "cache" / "o__r.git"
    cache.parent.mkdir()
    _git(tmp_path, "clone", "-q", "--bare", str(src), str(cache))
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(cache), capture_output=True, text=True, check=False).stdout.strip()
    return cache, sha


# ---------------------------------------------------------------- worktree race


@linux_only
def test_concurrent_worktree_adds_all_succeed(kr_remote, bare, tmp_path):
    cache, sha = bare
    errors, paths = [], [tmp_path / "work" / f"j-{i}" for i in range(8)]
    barrier = threading.Barrier(len(paths))

    def add(path):
        barrier.wait()
        try:
            kr_remote.add_worktree(cache, path, sha)
        except Exception as error:  # noqa: BLE001
            errors.append(error)

    threads = [threading.Thread(target=add, args=(p,)) for p in paths]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert all((p / "a.txt").is_file() for p in paths)
    for p in paths[:4]:
        kr_remote.remove_worktree(cache, p)
    assert not any(p.exists() for p in paths[:4])
    listed = subprocess.run(["git", "worktree", "list"], cwd=str(cache), capture_output=True, text=True, check=False).stdout
    assert str(paths[7]) in listed and str(paths[0]) not in listed


@linux_only
def test_worktree_lock_times_out(kr_remote, bare):
    cache, _ = bare
    result = []

    def second():
        try:
            with kr_remote.worktree_lock(cache, timeout=0.3):
                result.append("got it")
        except kr_remote.JobError as error:
            result.append(str(error))

    with kr_remote.worktree_lock(cache):
        t = threading.Thread(target=second)
        t.start()
        t.join(5)
    assert result and "timed out" in result[0]


@linux_only
def test_worktree_add_retries_once_on_the_race_error(kr_remote, bare, tmp_path, monkeypatch):
    cache, sha = bare
    real, calls = kr_remote.git, []

    def flaky(*args, **kw):
        if args[:2] == ("worktree", "add"):
            calls.append(args)
            if len(calls) == 1:
                return subprocess.CompletedProcess(args, 128, "", "fatal: could not open 'worktrees/J/gitdir'")
        return real(*args, **kw)

    monkeypatch.setattr(kr_remote, "git", flaky)
    monkeypatch.setattr(kr_remote.time, "sleep", lambda s: None)
    kr_remote.add_worktree(cache, tmp_path / "w" / "J", sha)
    assert len(calls) == 2 and (tmp_path / "w" / "J" / "a.txt").is_file()


@linux_only
def test_worktree_add_does_not_retry_other_errors(kr_remote, bare, tmp_path):
    cache, _ = bare
    with pytest.raises(kr_remote.JobError, match="worktree failed"):
        kr_remote.add_worktree(cache, tmp_path / "w" / "J", "0" * 40)


# ---------------------------------------------------------------- safe throttle retries


@linux_only
def test_workspace_snapshot_sees_commits_and_files(kr_remote, bare, tmp_path):
    cache, sha = bare
    work = tmp_path / "w" / "J"
    kr_remote.add_worktree(cache, work, sha)
    base = kr_remote.workspace_snapshot(work)
    assert kr_remote.workspace_snapshot(work) == base
    (work / "new.txt").write_text("x")
    edited = kr_remote.workspace_snapshot(work)
    assert edited != base
    (work / "a.txt").write_text("changed")
    assert kr_remote.workspace_snapshot(work) != edited
    assert kr_remote.workspace_snapshot(tmp_path / "missing") is None


def _snapshots(monkeypatch, mod, values):
    seq = iter(values)
    monkeypatch.setattr(mod, "workspace_snapshot", lambda *a: next(seq))


THROTTLED_LOG = "[claude] result: error (error), usd 3.5\nThrottlingException\n"


@linux_only
def test_retry_runs_when_the_attempt_changed_nothing(kr_remote, tmp_path, monkeypatch):
    _snapshots(monkeypatch, kr_remote, [("h", "", 1)] * 4)
    assert len(_drive(kr_remote, tmp_path, monkeypatch, {}, [THROTTLED_LOG, "ok\n"])) == 2


@linux_only
@pytest.mark.parametrize("after", [("new-head", "", 1), ("h", " M a.txt\n", 1), None])
def test_no_retry_when_the_attempt_committed_or_changed_files(kr_remote, tmp_path, monkeypatch, after):
    _snapshots(monkeypatch, kr_remote, [("h", "", 1), after])
    calls = _drive(kr_remote, tmp_path, monkeypatch, {}, [THROTTLED_LOG, "ok\n"])
    assert len(calls) == 1
    log = (tmp_path / "jobs" / "job-b" / "output.log").read_text()
    assert "not retrying" in log and "changed the workspace" in log


@linux_only
@pytest.mark.parametrize("engine,text", [
    ("kiro", "ClientThrottleError: too fast\n"), ("kiro", "Error: 429 Too Many Requests\n"),
    ("kiro", "Error: HTTP 429\n"), ("claude", "[claude] result: error\nAPI Error: 429 rate limit\n"),
    ("claude", "[claude] result: error\nBedrock ThrottlingException\n"),
    ("claude", "[claude] result: error\nrate_limit_error\n")])
def test_throttle_texts_are_classified(kr_remote, engine, text):
    assert kr_remote.classify_engine_unavailable(engine, 1, text)["reason"].endswith("throttle")


# ---------------------------------------------------------------- time limit warnings


@linux_only
def test_time_limit_warnings_are_logged_and_put(kr_remote, monkeypatch):
    puts, lines, now = [], [], [1000.0]
    monkeypatch.setattr(kr_remote, "put_live_file", lambda job, name, data, what, log=None: puts.append(
        (name, json.loads(data))) or True)

    class Stop:
        def wait(self, seconds):
            now[0] += seconds
            return False

    ends = 1000.0 + 45 * 60
    kr_remote.time_limit_watch("job", ends, Stop(), lines.append, clock=lambda: now[0])
    assert [p[1]["warned"] for p in puts] == [None, 30, 10]
    assert puts[0][0] == "time-limit-live" and puts[0][1]["ends_at"] == int(ends)
    assert len(lines) == 2 and "in 30 minutes" in lines[0] and "in 10 minutes" in lines[1]
    assert "safety branch" in lines[0]


@linux_only
def test_time_limit_skips_past_marks_and_stops_on_cancel(kr_remote, monkeypatch):
    puts, lines = [], []
    monkeypatch.setattr(kr_remote, "put_live_file", lambda *a, **k: puts.append(a) or True)
    stop = threading.Event()
    stop.set()
    kr_remote.time_limit_watch("job", time.time() + 5 * 60, stop, lines.append)  # both marks are past
    assert lines == [] and len(puts) == 1
    kr_remote.time_limit_watch("job", time.time() + 3600, stop, lines.append)  # stopped while waiting
    assert lines == []


def test_status_note_for_a_running_job_near_its_limit():
    now = 10_000.0
    job = {"id": "j20260101-000000-abcd", "state": "running", "ends_at": int(now + 25 * 60)}
    note = c.time_limit_note(job, now)
    assert "time limit in 25m" in note and "abcd" in note
    assert c.time_limit_note({**job, "ends_at": int(now + 31 * 60)}, now) is None
    assert c.time_limit_note({**job, "state": "finished:0"}, now) is None
    assert "past its time limit" in c.time_limit_note({**job, "ends_at": int(now - 5)}, now)
    assert c.time_limit_note({"id": "x", "state": "running"}, now) is None


def test_job_row_carries_ends_at_only_while_running():
    class S3:
        def __init__(self, files):
            self.files = files

        def get_object(self, Bucket, Key):
            name = Key.rsplit("/", 1)[-1]
            if name not in self.files:
                raise c.ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
            body = self.files[name].encode()
            return {"Body": types.SimpleNamespace(read=lambda: body), "LastModified": None}

    files = {"spec-live": json.dumps({"mode": "run", "prompt": "p"}), "heartbeat-live": str(int(time.time())),
             "time-limit-live": json.dumps({"ends_at": 12345, "warned": None})}
    row = c._job_from_s3(S3(files), "b", "dev/j20260101-000000-abcd/", time.time())
    assert row["state"] == "running" and row["ends_at"] == 12345
    assert c._clean_rows([row])[0]["ends_at"] == 12345
    done = c._job_from_s3(S3({**files, "exit_code": "0"}), "b", "dev/j20260101-000000-abcd/", time.time())
    assert "ends_at" not in done
