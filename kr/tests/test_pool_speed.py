"""Pool speedups: warm-up overlap, top-up after a claim, cold shard sessions returning to the pool."""

from __future__ import annotations

import json
import types

import pytest

from kiro_remote import commands as c
from kiro_remote import pool
from kiro_remote.config import KrError, State
from kiro_remote.shard import SessionRegistry

SID = "kr-dev-" + "a" * 32
SID2 = "kr-dev-" + "b" * 32
SID3 = "kr-dev-" + "c" * 32


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("KR_POOL_TOPUP", raising=False)
    monkeypatch.delenv(pool.TOPUP_ENV, raising=False)


class Ctx:
    def __init__(self):
        self.cfg = types.SimpleNamespace(idle_timeout=3600, developer="dev", profile=None, region="r")
        self.state = State.load()
        self.stopped = []

    def remote(self, session_id):
        ctx = self
        return types.SimpleNamespace(session_id=session_id, stop=lambda: ctx.stopped.append(session_id) or True)


def member(ctx, *ids):
    for session_id in ids:
        ctx.state.track_session(session_id, "exec")
        pool.add(session_id)
    ctx.state.save()


def set_size(n):
    pool._size_path().write_text(json.dumps({"size": n}), encoding="utf-8")


# ------------------------------------------------------------------ top-up


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(pool, "_spawn_topup", lambda ctx, n: calls.append(n))
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)
    return calls


def test_claim_refills_the_pool_to_its_size(spawned):
    ctx = Ctx()
    member(ctx, SID, SID2, SID3)
    set_size(3)
    assert pool.claim(ctx) in (SID, SID2, SID3)
    assert spawned == [1]
    assert pool.claim(ctx) is not None
    assert spawned == [1, 1]  # one more is missing now; the first request is not counted twice


def test_repeat_topup_in_the_window_does_not_repeat_a_request(spawned):
    ctx = Ctx()
    member(ctx, SID, SID2)
    set_size(2)
    pool.claim(ctx)
    assert pool.topup(ctx) == 0 and spawned == [1]


def test_topup_off_with_the_opt_out(spawned, monkeypatch):
    ctx = Ctx()
    member(ctx, SID)
    set_size(1)
    monkeypatch.setenv("KR_POOL_TOPUP", "0")
    assert pool.claim(ctx) == SID and spawned == []


def test_no_size_no_topup(spawned):
    ctx = Ctx()
    member(ctx, SID)
    assert pool.claim(ctx) == SID and spawned == []


def test_topup_respects_the_cap(spawned):
    ctx = Ctx()
    member(ctx, SID)
    for i in range(pool.MAX_POOL - 1):
        pool.add(f"kr-dev-{i:032d}")  # members without records still count against the cap
    set_size(pool.MAX_POOL + 5)
    assert pool.topup(ctx) == 0 and spawned == []


def test_spawn_failure_never_breaks_a_claim(monkeypatch):
    ctx = Ctx()
    member(ctx, SID)
    set_size(1)
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)

    def boom(*a, **k):
        raise OSError("no fork")
    monkeypatch.setattr(pool.subprocess, "Popen", boom)
    assert pool.claim(ctx) == SID


def test_spawn_is_detached_and_marks_the_child(monkeypatch):
    seen = {}
    monkeypatch.setattr(pool.subprocess, "Popen", lambda argv, **kw: seen.update(argv=argv, **kw))
    pool._spawn_topup(Ctx(), 2)
    assert seen["argv"][3:6] == ["pool", "start", "2"] and "--region" in seen["argv"][6:]  # options after the subcommand
    assert seen["env"][pool.TOPUP_ENV] == "1"
    assert seen.get("start_new_session") or seen.get("creationflags")


# ------------------------------------------------------------------ warm-up overlap


def test_warm_starts_the_wake_before_the_import_and_shares_the_snapshot(monkeypatch):
    order = []

    class Waker:
        def __init__(self, remote):
            order.append("wake")
            self.thread = types.SimpleNamespace(join=lambda *a: None, is_alive=lambda: False)

        def join(self):
            order.append("join")

    def imp(ctx, remote, root, job_id, repo, history, shared=None, ready=None, **kw):
        order.append("import")
        assert shared == "SHARED"
        ready()

    monkeypatch.setattr(c, "_BackgroundWake", Waker)
    monkeypatch.setattr(c, "_import_changes", imp)
    monkeypatch.setattr(c, "_start_recorded", lambda *a: order.append("start"))
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "done")
    monkeypatch.setattr(c, "exit_status", lambda state: 0)
    pool._warm(Ctx(), SID, None, {"slug": "o/r"}, None, "SHARED")
    assert order == ["wake", "import", "join", "join", "start"]


def test_warm_failed_wake_surfaces_and_skips_the_start(monkeypatch):
    class Waker:
        def __init__(self, remote):
            self.thread = types.SimpleNamespace(join=lambda *a: None, is_alive=lambda: False)

        def join(self):
            raise KrError("wake failed")

    started = []
    monkeypatch.setattr(c, "_BackgroundWake", Waker)
    monkeypatch.setattr(c, "_import_changes", lambda *a, **k: a[7]())
    monkeypatch.setattr(c, "_start_recorded", lambda *a: started.append(1))
    with pytest.raises(KrError, match="wake failed"):
        pool._warm(Ctx(), SID, None, {"slug": "o/r"}, None, None)
    assert started == []


# ------------------------------------------------------------------ shard returns cold sessions


def registry(ctx, monkeypatch, keep=False):
    member(ctx, SID)
    reg = SessionRegistry(ctx, keep, "o/r")
    assert reg.use_pool
    monkeypatch.setattr("kiro_remote.shard.claim", lambda *a, **k: None)  # no idle member: a cold start
    return reg


def test_healthy_cold_session_joins_the_pool(monkeypatch):
    ctx = Ctx()
    reg = registry(ctx, monkeypatch)
    session = reg.new()
    assert session in reg.live
    reg.stop(session, True)
    assert ctx.stopped == [] and session in pool.pool_ids()
    assert pool._read()[1][session] == "o/r"


def test_unhealthy_cold_session_is_stopped(monkeypatch):
    ctx = Ctx()
    reg = registry(ctx, monkeypatch)
    session = reg.new()
    reg.stop(session, False)
    assert ctx.stopped == [session] and session not in pool.pool_ids()


def test_full_pool_stops_the_cold_session(monkeypatch):
    ctx = Ctx()
    reg = registry(ctx, monkeypatch)
    session = reg.new()
    monkeypatch.setattr(pool, "MAX_POOL", 1)
    reg.stop(session, True)
    assert ctx.stopped == [session]


def test_no_pool_stops_the_cold_session():
    ctx = Ctx()
    reg = SessionRegistry(ctx, False, "o/r")
    assert not reg.use_pool
    session = reg.new()
    reg.stop(session, True)
    assert ctx.stopped == [session]


def test_keep_sessions_never_go_to_the_pool(monkeypatch):
    ctx = Ctx()
    reg = registry(ctx, monkeypatch, keep=True)
    session = reg.new()
    reg.stop_all()
    assert ctx.stopped == [] and session not in pool.pool_ids()
