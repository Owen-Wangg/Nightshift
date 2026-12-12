"""R4 pool state: job records of running jobs survive the cap, pool status runs in parallel, top-up log cap."""

from __future__ import annotations

import threading
import time
import types

import pytest

from kiro_remote import pool
from kiro_remote.config import MAX_JOBS, SESSION_MAX_SECONDS, JobRecord, State, _cap_jobs

SID = "kr-dev-" + "a" * 32


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    yield
    pool.release_hold()


class Ctx:
    def __init__(self):
        self.cfg = types.SimpleNamespace(idle_timeout=3600, developer="dev", profile=None, region=None)
        self.state = State.load()


def job(n, session="s", started=0.0):
    return JobRecord(f"j{n:04d}", session, "run", None, "x", started)


def test_cap_keeps_recent_unfinished_job_beyond_the_limit():
    now = 10_000_000.0
    running = job(0, SID, now - 5 * 3600)  # 5 h old: may still run
    finished = [job(n, "s", now - 3600 + n) for n in range(1, MAX_JOBS + 1)]
    kept = _cap_jobs(sorted([running, *finished], key=lambda j: j.started), now)
    assert running in kept
    assert len(kept) == MAX_JOBS + 1


def test_cap_evicts_records_older_than_a_session_lifetime_first():
    now = 10_000_000.0
    stale = [job(n, "s", now - SESSION_MAX_SECONDS - 100 + n) for n in range(5)]
    fresh = [job(n, "s", now - 100 + n) for n in range(10, 10 + MAX_JOBS - 2)]
    kept = _cap_jobs(stale + fresh, now)
    assert len(kept) == MAX_JOBS
    assert kept[:2] == stale[-2:] and kept[2:] == fresh


def test_claim_skips_session_of_old_unfinished_job_after_100_newer_records(monkeypatch):
    ctx = Ctx()
    now = time.time()
    ctx.state.track_session(SID, "exec")
    pool.add(SID)
    ctx.state.add_job(job(0, SID, now - 4 * 3600))
    for n in range(1, MAX_JOBS + 20):
        ctx.state.add_job(job(n, "other", now - 3000 + n))
    ctx.state.save()
    saved = State.load()
    assert any(j.session == SID for j in saved.jobs)
    from kiro_remote import commands as c
    monkeypatch.setattr(c, "_exit_code", lambda _c, _j: None)
    monkeypatch.setattr(c, "looks_dead", lambda *_: False)
    ctx.__dict__["remote"] = lambda sid: types.SimpleNamespace()
    assert pool.is_busy(ctx, SID, saved.jobs)
    assert pool.claim(ctx) is None


def test_pool_status_checks_sessions_in_parallel_and_keeps_order(monkeypatch, capsys):
    ctx = Ctx()
    ids = [f"kr-dev-{i:032x}" for i in range(6)]
    for i, sid in enumerate(ids):
        ctx.state.track_session(sid, "exec", time.time() - 100 + i)
        pool.add(sid)
    ctx.state.save()
    barrier = threading.Barrier(6, timeout=5)  # all six calls must be in flight at once

    def busy(_ctx, sid, jobs=None):
        barrier.wait()
        return sid == ids[2]

    monkeypatch.setattr(pool, "is_busy", busy)
    assert pool.cmd_pool_status(ctx) == 0
    rows = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("kr-dev-")]
    assert [r.split()[0] for r in rows] == ids
    assert rows[2].endswith("busy") and rows[0].endswith("idle")


def test_topup_log_is_truncated_past_one_megabyte(monkeypatch, tmp_path):
    log = tmp_path / "pool-topup.log"
    log.write_bytes(b"x" * (pool.TOPUP_LOG_MAX + 1))
    seen = {}

    def popen(argv, stdout=None, **_kw):
        seen["size"] = log.stat().st_size
        stdout.write(b"new")

    monkeypatch.setattr(pool.subprocess, "Popen", popen)
    pool._spawn_topup(Ctx(), 1)
    assert seen["size"] == 0
    assert log.read_bytes() == b"new"


def test_topup_log_below_the_cap_is_appended(monkeypatch, tmp_path):
    log = tmp_path / "pool-topup.log"
    log.write_bytes(b"old")
    monkeypatch.setattr(pool.subprocess, "Popen", lambda argv, stdout=None, **_kw: stdout.write(b"+new"))
    pool._spawn_topup(Ctx(), 1)
    assert log.read_bytes() == b"old+new"
