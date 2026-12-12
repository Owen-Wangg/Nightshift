"""Faster polling and starting: quick first poll, parallel exit-code reads, threaded command starts, early wake."""

from __future__ import annotations

import threading
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from kiro_remote import aws
from kiro_remote import commands as c
from kiro_remote import flow as f
from kiro_remote.config import Config, KrError


def test_quick_poll_sequence_starts_at_one_second_and_stops_at_the_cap():
    quick = aws.QUICK_POLL_FIRST_SECONDS
    assert [aws.poll_delay(n, 12, quick) for n in range(6)] == [1.0, 1.0, 2.0, 4.0, 8.0, 12]
    assert [aws.poll_delay(n, 10, quick) for n in range(6)] == [1.0, 1.0, 2.0, 4.0, 8.0, 10]
    assert aws.poll_delay(0, 0.5, quick) == 0.5
    assert [aws.poll_delay(n, 15) for n in range(4)] == [3.0, 3.0, 6.0, 12.0]  # kr fan keeps its pace


def test_read_exit_code_fetches_both_objects_at_the_same_time():
    both_started = threading.Barrier(2, timeout=5)  # only passes when the two reads overlap

    def get(key):
        both_started.wait()
        return ("7\n", 5.0) if key.endswith("exit_code-live") else ("9", 6.0)

    assert aws.read_exit_code(get, "p/") == ("7", 5.0)


def test_read_exit_code_falls_back_to_the_mount_file_of_an_old_runtime():
    objects = {"p/exit_code": ("3\n", 8.0)}
    assert aws.read_exit_code(lambda key: objects.get(key, (None, None)), "p/") == ("3", 8.0)
    assert aws.read_exit_code(lambda key: (None, None), "p/") == ("", None)
    assert aws.read_exit_code(lambda key: ("  ", 1.0), "p/") == ("", None)


def test_read_exit_code_error_rules_are_unchanged():
    class Boom(Exception):
        pass

    def live_fails(key):
        if key.endswith("-live"):
            raise Boom("live")
        return ("0", 1.0)

    with pytest.raises(Boom):
        aws.read_exit_code(live_fails, "p/")

    def mount_fails(key):
        if key.endswith("-live"):
            return ("4", 2.0)
        raise Boom("mount")

    assert aws.read_exit_code(mount_fails, "p/") == ("4", 2.0)  # the live object was enough, as before

    def mount_fails_and_live_empty(key):
        if key.endswith("-live"):
            return (None, None)
        raise Boom("mount")

    with pytest.raises(Boom):
        aws.read_exit_code(mount_fails_and_live_empty, "p/")


# ------------------------------------------------------------------ RuntimeStarter on a thread pool


class _Remote:
    session_id = "sess-0123456789"

    def wake(self):
        pass


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    return c.Context()


REPO = types.SimpleNamespace(slug="o/r", to_json=lambda: {"slug": "o/r"})
EXEC_REPO = {"slug": "o/r", "upstream": "u", "remotes": {}}


def _commands(n):
    return [f.JobRequest(f"t{i}", "test", command=f"cmd {i}") for i in range(n)]


def test_command_jobs_start_in_parallel_record_first_and_keep_the_request_order(ctx, monkeypatch):
    overlap = threading.Barrier(3, timeout=5)  # three starts must be in flight together
    events, lock = [], threading.Lock()
    saves = {"now": 0, "max": 0}
    real_save = ctx.state.save

    def counting_save():
        with lock:
            saves["now"] += 1
            saves["max"] = max(saves["max"], saves["now"])
        real_save()
        with lock:
            saves["now"] -= 1

    monkeypatch.setattr(ctx.state, "save", counting_save)
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)

    def start_recorded(ctx_, remote, job_id, mode, slug, summary, spec, engine="kiro"):
        ctx_.record(job_id, remote.session_id, mode, slug, summary, engine)
        with lock:
            events.append(("recorded", job_id, [j.id for j in ctx_.state.jobs]))
        overlap.wait()
        with lock:
            events.append(("started", job_id))

    monkeypatch.setattr(c, "_start_recorded", start_recorded)
    requests = _commands(3)
    out = f.RuntimeStarter(ctx, _Remote(), REPO, Path("."), EXEC_REPO).start(requests)
    assert list(out) == ["t0", "t1", "t2"] and all(s.job_id for s in out.values())
    assert len({s.job_id for s in out.values()}) == 3
    for kind, job_id, *rest in events:  # each job is in the state before its own start finished
        if kind == "recorded":
            assert job_id in rest[0]
            assert events.index((kind, job_id, rest[0])) < events.index(("started", job_id))
    assert saves["max"] == 1  # the saves never overlap
    assert sorted(j.id for j in ctx.state.jobs) == sorted(s.job_id for s in out.values())


def test_a_failed_command_start_is_reported_in_its_own_slot(ctx, monkeypatch):
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)

    def start_recorded(ctx_, remote, job_id, mode, slug, summary, spec, engine="kiro"):
        if summary == "cmd 1":
            raise KrError("refused\nsecond line")

    monkeypatch.setattr(c, "_start_recorded", start_recorded)
    out = f.RuntimeStarter(ctx, _Remote(), REPO, Path("."), EXEC_REPO).start(_commands(3))
    assert list(out) == ["t0", "t1", "t2"]
    assert out["t0"].job_id and out["t2"].job_id
    assert out["t1"].job_id is None and out["t1"].error == "refused"


def test_the_state_is_unwrapped_after_the_start(ctx, monkeypatch):
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)
    monkeypatch.setattr(c, "_start_recorded", lambda *a, **k: None)
    f.RuntimeStarter(ctx, _Remote(), REPO, Path("."), EXEC_REPO).start(_commands(2))
    assert "save" not in vars(ctx.state) and "add_job" not in vars(ctx.state)


# ------------------------------------------------------------------ kr shard wakes before the snapshot


def test_shard_starts_the_wake_before_the_snapshot_and_joins_before_the_start(monkeypatch):
    from kiro_remote import shard

    order = []

    class Remote:
        def wake(self):
            order.append("wake")

    class Sessions:
        def new(self):
            return "s1"

        def holding(self, session):
            import contextlib

            return contextlib.nullcontext()

        def recorded(self, session):
            pass

    ctx = types.SimpleNamespace(remote=lambda session: Remote())
    run = types.SimpleNamespace(cancel=threading.Event(), sessions=Sessions(), ctx=ctx, root=Path("."),
                                repo={"slug": "o/r"}, subdir=None, history=False, snapshots=None)
    result = shard.ShardResult(0, ["tests/test_a.py"])

    def import_changes(*args, **kwargs):
        order.append("snapshot")

    monkeypatch.setattr(c, "_import_changes", import_changes)
    monkeypatch.setattr(c, "_start_recorded", lambda *a, **k: order.append("start"))
    shard._start_shard(run, result, "pytest")
    assert order[0] == "wake" or order[:2] == ["snapshot", "wake"]  # the wake runs on a thread, started first
    assert order[-1] == "start" and order.count("wake") == 1
