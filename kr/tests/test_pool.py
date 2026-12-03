"""Warm session pool: claiming, busy detection, shard and --new-session use, pool commands."""

from __future__ import annotations

import time
import types

import pytest

from kiro_remote import commands as c
from kiro_remote import pool, sessions
from kiro_remote.config import JobRecord, KrError, State
from kiro_remote.shard import SessionRegistry

SID = "kr-dev-" + "a" * 32
SID2 = "kr-dev-" + "b" * 32


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))


class Ctx:
    def __init__(self):
        self.cfg = types.SimpleNamespace(idle_timeout=3600, developer="dev")
        self.state = State.load()
        self.stopped = []

    def remote(self, session_id):
        ctx = self
        return types.SimpleNamespace(session_id=session_id, stop=lambda: ctx.stopped.append(session_id) or True)


def pooled(ctx, *ids):
    for session_id in ids:
        ctx.state.track_session(session_id, "exec")
        pool.add(session_id)
    ctx.state.save()


def test_claim_takes_idle_and_lease_blocks_second(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)
    assert pool.claim(ctx) == SID
    assert pool.claim(ctx) is None  # leased


def test_claim_skips_busy_and_ended(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID, SID2)
    monkeypatch.setattr(pool, "is_busy", lambda _c, sid, jobs=None: sid == SID)
    assert pool.claim(ctx) == SID2
    ctx.state.forget_session(SID2)
    ctx.state.save()
    assert pool.claim(ctx) is None


def test_claim_without_pool_is_none():
    assert pool.claim(Ctx()) is None


def test_is_busy_follows_exit_code(monkeypatch):
    ctx = Ctx()
    ctx.state.add_job(JobRecord(id="j1", session=SID, mode="exec", repo=None, summary="x", started=time.time()))
    ctx.state.save()
    monkeypatch.setattr(c, "_exit_code", lambda _c, _j: None)
    monkeypatch.setattr(c, "_heartbeat_stale", lambda *_: False)
    assert pool.is_busy(ctx, SID)
    assert not pool.is_busy(ctx, SID2)
    monkeypatch.setattr(c, "_exit_code", lambda _c, _j: "0")
    assert not pool.is_busy(ctx, SID)


def test_registry_uses_pool_first_and_never_stops_it(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)
    registry = SessionRegistry(ctx, keep=False)
    assert registry.new() == SID
    cold = registry.new()
    assert cold != SID
    registry.stop_all()
    assert ctx.stopped == [cold]
    registry.stop(SID)
    assert SID not in ctx.stopped


def test_work_session_new_takes_pool(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)
    ctx.boto, ctx.cfg.runtime_arn = None, "arn"
    remote = c.Context.work_session(ctx, True, "exec")
    assert remote.session_id == SID
    assert State.load().session == SID


def test_work_session_without_new_takes_pool_and_reuses_current(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_: False)
    ctx.boto, ctx.cfg.runtime_arn = None, "arn"
    assert c.Context.work_session(ctx, False, "exec").session_id == SID
    assert c.Context.work_session(ctx, False, "exec").session_id == SID  # the current session, no second claim


def test_work_session_without_pool_starts_cold():
    ctx = Ctx()
    ctx.boto, ctx.cfg.runtime_arn = None, "arn"
    assert c.Context.work_session(ctx, False, "exec").session_id.startswith("kr-dev-")


def test_pool_start_prunes_stale_entries_and_caps_total(monkeypatch, tmp_path):
    ctx = start_ctx(monkeypatch, tmp_path, lambda *_: None)
    pooled(ctx, *[f"kr-dev-{i:032d}" for i in range(15)])
    pool.add("kr-dev-" + "9" * 32)  # no session record: stale
    with pytest.raises(KrError, match="limit is 16"):
        pool.cmd_pool_start(ctx, 2)
    assert "kr-dev-" + "9" * 32 not in pool.pool_ids()
    assert len(pool.pool_ids()) == 15
    assert pool.cmd_pool_start(ctx, 1) == 0
    assert len(pool.pool_ids()) == 16


def test_describe_marks_pool():
    ctx = Ctx()
    pooled(ctx, SID)
    lines = sessions.describe(State.load().sessions, None, 3600, time.time(), frozenset({SID}))
    assert " pool " in lines[1]


def test_pool_stop_stops_members_and_status(capsys):
    ctx = Ctx()
    pooled(ctx, SID)
    assert pool.cmd_pool_stop(ctx) == 0
    assert ctx.stopped == [SID]
    assert pool.pool_ids() == set()
    assert State.load().sessions == []
    assert pool.cmd_pool_status(ctx) == 0


def test_cli_pool_parses():
    from kiro_remote.cli import _parser

    args = _parser().parse_args(["pool", "start", "3"])
    assert (args.action, args.count) == ("start", 3)


# ------------------------------------------------------------------ fixes from the board review


def test_busy_check_sees_a_job_another_process_saved(monkeypatch):
    ctx = Ctx()  # loaded before the job exists
    pooled(ctx, SID)
    other = State.load()
    other.add_job(JobRecord(id="j9", session=SID, mode="exec", repo=None, summary="x", started=time.time()))
    other.save()
    monkeypatch.setattr(c, "_exit_code", lambda _c, _j: None)
    monkeypatch.setattr(c, "_heartbeat_stale", lambda *_: False)
    assert ctx.state.jobs == []
    assert pool.claim(ctx) is None


def test_release_clears_and_refresh_sets_the_claim_stamp(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    assert pool.claim(ctx) == SID
    assert pool.claim(ctx) is None
    pool.release(SID)
    assert pool._load()[SID] == 0.0
    assert pool.claim(ctx) == SID
    pool.release(SID)
    pool.refresh(SID)
    assert pool._load()[SID] > 0
    pool.release("not-a-member")  # no-op
    assert set(pool._load()) == {SID}


def test_claim_prefers_sessions_warmed_for_the_repo(monkeypatch):
    ctx = Ctx()
    for session_id, slug in ((SID, "o/other"), (SID2, "o/mine")):
        ctx.state.track_session(session_id, "exec")
        pool.add(session_id, slug)
    ctx.state.save()
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    assert pool.claim(ctx, repo="o/mine") == SID2
    assert pool.claim(ctx, repo="o/mine") == SID  # falls back to the other repository's session
    assert pool.claim(ctx, repo="o/mine") is None
    pool.forget([SID])
    assert pool._read()[1] == {SID2: "o/mine"}


def test_registry_releases_healthy_session_for_immediate_reuse(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    registry = SessionRegistry(ctx, keep=False)
    assert registry.new() == SID
    registry.recorded(SID)
    assert pool._load()[SID] > 0
    registry.stop(SID, healthy=True)
    assert pool._load()[SID] == 0.0
    assert registry.new() == SID


def test_registry_unhealthy_pooled_session_is_forgotten_and_stopped(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)
    registry = SessionRegistry(ctx, keep=False)
    registry.new()
    before = State.load().sessions[0].last_used
    registry.stop(SID, healthy=False)
    assert ctx.stopped == [SID]
    assert pool.pool_ids() == set()
    assert SID in State.load().stopped and State.load().sessions == []
    assert before > 0


def test_registry_keeps_the_record_when_the_stop_fails(monkeypatch, capsys):
    ctx = Ctx()
    pooled(ctx, SID)
    monkeypatch.setattr(pool, "is_busy", lambda *_a, **_k: False)

    def boom():
        raise RuntimeError("net down")
    ctx.remote = lambda session_id: types.SimpleNamespace(stop=boom)
    registry = SessionRegistry(ctx, keep=False)
    registry.new()
    registry.stop(SID, healthy=False)
    assert pool.pool_ids() == set()
    assert [r.id for r in State.load().sessions] == [SID]
    assert f"kr stop --session {SID}" in capsys.readouterr().err


def start_ctx(monkeypatch, tmp_path, warm):
    ctx = Ctx()
    ctx.cfg.idle_timeout = 3600
    ctx.s3 = lambda: None
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda: tmp_path)
    monkeypatch.setattr(c, "_exec_repo", lambda _c, _r: {"slug": "o/mine"})
    monkeypatch.setattr(pool, "_warm", warm)
    ids = iter([SID, SID2])
    monkeypatch.setattr(pool, "new_session_id", lambda _d: next(ids))
    return ctx


def test_pool_start_failed_stop_keeps_the_record(monkeypatch, tmp_path, capsys):
    def warm(ctx, session_id, *_):
        if session_id == SID:
            raise KrError("warm failed")
    ctx = start_ctx(monkeypatch, tmp_path, warm)

    def remote(session_id):
        def stop():
            if session_id == SID:
                raise RuntimeError("net down")
            return True
        return types.SimpleNamespace(stop=stop)
    ctx.remote = remote
    assert pool.cmd_pool_start(ctx, 2) == 1
    out = capsys.readouterr().err
    assert f"kr stop --session {SID}" in out
    assert [r.id for r in State.load().sessions] == [SID, SID2]
    assert pool.pool_ids() == {SID2}
    assert pool._read()[1] == {SID2: "o/mine"}


def test_pool_start_forgets_a_failed_session_that_stopped(monkeypatch, tmp_path, capsys):
    def warm(ctx, session_id, *_):
        raise KrError("warm failed")
    ctx = start_ctx(monkeypatch, tmp_path, warm)
    assert pool.cmd_pool_start(ctx, 2) == 1
    assert sorted(ctx.stopped) == sorted([SID, SID2])
    assert State.load().sessions == []


def test_pool_start_ctrl_c_stops_sessions_not_added(monkeypatch, tmp_path, capsys):
    def warm(ctx, session_id, *_):
        if session_id == SID2:
            raise KeyboardInterrupt
    ctx = start_ctx(monkeypatch, tmp_path, warm)
    assert pool.cmd_pool_start(ctx, 2) == 130
    assert SID2 in ctx.stopped
    assert pool.pool_ids() <= {SID}
    assert SID2 in State.load().stopped
    assert "Interrupted" in capsys.readouterr().err


# ------------------------------------------------------------------ r10 pool


def break_state(monkeypatch):
    from pathlib import Path

    orig = Path.read_text

    def read_text(self, *a, **k):
        if self.name == "state.json":
            raise PermissionError("locked")
        return orig(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read_text)


def test_pool_stop_stops_ids_when_state_is_unreadable(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    break_state(monkeypatch)
    assert pool.cmd_pool_stop(ctx) == 0
    assert ctx.stopped == [SID]
    assert pool.pool_ids() == set()


def test_pool_stop_stops_ids_with_no_state_record():
    ctx = Ctx()
    pool.add(SID)
    assert pool.cmd_pool_stop(ctx) == 0
    assert ctx.stopped == [SID]
    assert pool.pool_ids() == set()


def test_pool_stop_keeps_an_id_whose_stop_failed(capsys):
    ctx = Ctx()
    pool.add(SID)
    pool.add(SID2)

    def remote(session_id):
        def stop():
            if session_id == SID:
                raise RuntimeError("network down")
        return types.SimpleNamespace(stop=stop)
    ctx.remote = remote
    assert pool.cmd_pool_stop(ctx) == 1
    assert pool.pool_ids() == {SID}


def test_pool_start_and_status_refuse_unreadable_state(monkeypatch):
    ctx = Ctx()
    pooled(ctx, SID)
    break_state(monkeypatch)
    with pytest.raises(KrError):
        pool.cmd_pool_start(ctx, 1)
    with pytest.raises(KrError):
        pool.cmd_pool_status(ctx)
    assert pool.pool_ids() == {SID}


def test_is_busy_asks_the_live_session_when_s3_is_silent(monkeypatch):
    ctx = Ctx()
    ctx.state.add_job(JobRecord(id="j1", session=SID, mode="exec", repo=None, summary="x", started=1.0))
    ctx.state.save()
    monkeypatch.setattr(c, "_exit_code", lambda _c, _j: None)
    monkeypatch.setattr(c, "_heartbeat_stale", lambda *_: True)
    listing = [{"id": "j1", "state": "running"}]
    ctx.remote = lambda sid: types.SimpleNamespace(run_json=lambda _cmd: listing)
    assert pool.is_busy(ctx, SID)
    listing[0]["state"] = "stopped"
    assert not pool.is_busy(ctx, SID)
