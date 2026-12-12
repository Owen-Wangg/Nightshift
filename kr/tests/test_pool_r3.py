"""R3 pool and shard fixes: top-up flags, stamp after spawn, log file, failed shards, final log, parallel busy."""

from __future__ import annotations

import json
import threading
import types

import pytest

from kiro_remote import commands as c
from kiro_remote import pool, shard
from kiro_remote.config import State
from kiro_remote.shard import SessionRegistry, ShardResult

SID = "kr-dev-" + "a" * 32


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
        return types.SimpleNamespace(stop=lambda: self.stopped.append(session_id) or True)


def set_size(n):
    pool._size_path().write_text(json.dumps({"size": n}), encoding="utf-8")


def test_windows_topup_has_no_console_window(monkeypatch):
    seen = {}
    monkeypatch.setattr(pool.sys, "platform", "win32")
    monkeypatch.setattr(pool.subprocess, "Popen", lambda argv, **kw: seen.update(kw))
    pool._spawn_topup(Ctx(), 1)
    flags = seen["creationflags"]
    assert flags & 0x08000000 and flags & 0x200 and not flags & 0x8


def test_topup_child_output_goes_to_a_log(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(pool.subprocess, "Popen", lambda argv, **kw: seen.update(kw))
    pool._spawn_topup(Ctx(), 1)
    assert seen["stdout"] not in (None, pool.subprocess.DEVNULL)
    assert seen["stderr"] == pool.subprocess.STDOUT
    assert (tmp_path / "pool-topup.log").exists()


def test_failed_spawn_leaves_no_stamp(monkeypatch, tmp_path):
    ctx = Ctx()
    ctx.state.track_session(SID, "exec")
    ctx.state.save()
    pool.add(SID)
    pool.refresh(SID)  # claimed: no free member, so the pool is below its size
    set_size(2)

    def boom(*a, **k):
        raise OSError("no fork")
    monkeypatch.setattr(pool.subprocess, "Popen", boom)
    assert pool.topup(ctx) == 0
    assert not (tmp_path / "pool-topup.json").exists()


def test_failed_shard_session_is_stopped_not_pooled(monkeypatch):
    ctx = Ctx()
    ctx.state.track_session(SID, "exec")
    ctx.state.save()
    pool.add(SID)
    monkeypatch.setattr("kiro_remote.shard.claim", lambda *a, **k: None)
    reg = SessionRegistry(ctx, False, "o/r")
    cold = reg.new()
    reg.stop(cold, True, False)  # healthy (it ran) but the shard failed: its files are dirty
    assert ctx.stopped == [cold] and cold not in pool.pool_ids()


def test_run_shard_passes_the_state_to_the_registry(monkeypatch):
    calls = []
    sessions = types.SimpleNamespace(keep=False, stop=lambda s, healthy=True, passed=None: calls.append((healthy, passed)),
                                     is_pooled=lambda s: False)
    run = types.SimpleNamespace(sessions=sessions, timeout=1, cancel=threading.Event())
    monkeypatch.setattr(shard, "_start_shard", lambda r, res, cmd: setattr(res, "job_id", "j-abcd"))
    monkeypatch.setattr(shard, "_wait_exit", lambda r, res: "1")
    monkeypatch.setattr(shard, "_read_log", lambda *a: "1 failed in 1s\n")
    monkeypatch.setattr(c, "exit_status", lambda code: 1)
    result = ShardResult(index=0, files=["a.py"])
    result.session = SID
    shard.run_shard(run, result, "pytest", False)
    assert result.state == "failed" and calls == [(True, False)]


def test_read_log_uses_the_final_log_without_polling(monkeypatch):
    class Ctx2:
        def remote(self, session):
            raise RuntimeError("gone")

        def s3(self):
            return object()
        cfg = types.SimpleNamespace(bucket="b", developer="dev")

    run = types.SimpleNamespace(ctx=Ctx2(), poll=3)
    monkeypatch.setattr(c, "_final_log", lambda *a: ("3 passed in 1s\n", None))
    monkeypatch.setattr(c, "_s3_text", lambda *a: pytest.fail("output.log read although output-final.log was whole"))
    monkeypatch.setattr(shard.time, "sleep", lambda s: pytest.fail("slept"))
    assert "3 passed" in shard._read_log(run, "j20261208-000000-abcdef", "sess-1")


def test_busy_sessions_reads_in_parallel(monkeypatch):
    ctx = Ctx()
    ids = ["kr-dev-" + ch * 32 for ch in "abc"]
    for i in ids:
        ctx.state.track_session(i, "exec")
        ctx.state.jobs.append(types.SimpleNamespace(id="j" + i[-4:], session=i, started=0))
    for record in ctx.state.sessions:
        record.last_used = 0
    barrier = threading.Barrier(3, timeout=5)

    def fake_busy(_ctx, sid, jobs=None):
        barrier.wait()  # all three reads must be in flight together
        return sid != ids[0]
    monkeypatch.setattr(pool, "is_busy", fake_busy)
    found = pool.busy_sessions(ctx, ctx.state, 60, 10_000.0)
    assert found == frozenset(ids[1:])
