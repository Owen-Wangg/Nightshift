"""State caps and merge invariants, lock permission errors, Config.load edge cases, session_ended."""

from __future__ import annotations

import json
import os
import time

import pytest

from kiro_remote import config, sessions
from kiro_remote.config import (
    MAX_JOBS,
    MAX_SESSIONS,
    MAX_STOPPED,
    SESSION_MAX_SECONDS,
    Config,
    JobRecord,
    KrError,
    SessionRecord,
    State,
    file_lock,
)

GOOD = {"profile": "dev", "region": "ca-central-1", "prefix": "kr", "developer": "alice", "github_user": "alice",
        "bucket": "b", "runtime_arn": "arn", "stack": "kr-alice", "idle_timeout": 3600}


@pytest.fixture(autouse=True)
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    return tmp_path


def job(n, started=None):
    return JobRecord(f"j{n}", "s", "run", None, "x", float(n if started is None else started))


# ---------------------------------------------------------------- caps


def test_save_keeps_only_the_newest_jobs():
    state = State(jobs=[job(n) for n in range(1, MAX_JOBS + 2)])
    state.save()
    ids = [j.id for j in State.load().jobs]
    assert len(ids) == MAX_JOBS and "j1" not in ids and f"j{MAX_JOBS + 1}" in ids


def test_save_keeps_only_the_newest_sessions():
    state = State(sessions=[SessionRecord(f"s{n}", float(n), float(n)) for n in range(1, MAX_SESSIONS + 2)])
    state.save()
    ids = [r.id for r in State.load().sessions]
    assert len(ids) == MAX_SESSIONS and "s1" not in ids and f"s{MAX_SESSIONS + 1}" in ids


def test_stopped_ids_are_capped_above_the_session_cap():
    assert MAX_STOPPED > MAX_SESSIONS
    state = State(stopped=[f"x{n}" for n in range(MAX_STOPPED + 1)])
    state.save()
    stopped = State.load().stopped
    assert len(stopped) == MAX_STOPPED and "x0" not in stopped and f"x{MAX_STOPPED}" in stopped


def test_a_stopped_session_is_not_brought_back_by_a_stale_copy():
    stale = State()
    stale.track_session("s1", "run", 100.0)
    stale.save()
    other = State.load()
    other.forget_session("s1")
    other.save()
    stale.save()  # still holds s1 as a live session
    after = State.load()
    assert "s1" in after.stopped and all(r.id != "s1" for r in after.sessions)


def test_stopped_session_is_not_resurrected_as_current():
    first = State()
    first.touch_session("s1")
    first.save()
    mine = State.load()
    mine.forget_session("s1")
    mine.save()
    assert State.load().session is None


# ---------------------------------------------------------------- session merge



@pytest.mark.parametrize("disk,mine,started,mode", [
    pytest.param((0.0, "other"), (50.0, "run"), 50.0, "run"),
    pytest.param((50.0, "exec"), (0.0, "run"), 50.0, "exec"),
    ((10.0, "exec"), (50.0, "run"), 10.0, "exec"),  # the earlier record names the mode
    ((50.0, "exec"), (10.0, "run"), 10.0, "run"),
])
def test_session_merge_takes_earliest_known_start_and_that_records_mode(disk, mine, started, mode):
    on_disk = State(sessions=[SessionRecord("s", disk[0], 20.0, disk[1])])
    on_disk.save()
    state = State(sessions=[SessionRecord("s", mine[0], 30.0, mine[1])])
    state.save()
    (record,) = State.load().sessions
    assert (record.started, record.mode, record.last_used) == (started, mode, 30.0)


def test_unknown_start_on_both_sides_stays_unknown():
    State(sessions=[SessionRecord("s", 0.0, 1.0, "other")]).save()
    State(sessions=[SessionRecord("s", 0.0, 2.0, "run")]).save()
    (record,) = State.load().sessions
    assert record.started == 0.0 and record.last_used == 2.0


def test_session_is_fresh_boundary_at_idle_timeout_minus_60(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 10_000.0)
    state = State(session="s", session_used=10_000.0 - (900 - 60) + 0.5)
    assert state.session_is_fresh(900)
    state.session_used = 10_000.0 - (900 - 60)
    assert not state.session_is_fresh(900)


def test_session_never_used_is_not_fresh():
    assert not State(session="s", session_used=0.0).session_is_fresh(3600)
    assert not State(session=None, session_used=time.time()).session_is_fresh(3600)


# ---------------------------------------------------------------- session_ended / within_lifetime


@pytest.mark.parametrize("case,ended", [
    ("stopped", True),
    ("current and fresh", False),
    ("no evidence", False),
    ("under 8 hours", False),
    ("exactly 8 hours", True),
])
def test_session_ended_table(case, ended):
    now = 1_000_000.0
    state = State()
    if case == "stopped":
        state.stopped = ["s"]
    elif case == "current and fresh":
        state.session = "s"
        # session_is_fresh reads the wall clock
        now = time.time()
        state.session_used = now - 10
        state.sessions = [SessionRecord("s", now - 100, now - 10)]
    elif case == "under 8 hours":
        state.sessions = [SessionRecord("s", now - SESSION_MAX_SECONDS + 1, now)]
    elif case == "exactly 8 hours":
        state.sessions = [SessionRecord("s", now - SESSION_MAX_SECONDS, now)]
    assert sessions.session_ended(state, "s", 3600, now) is ended


def test_within_lifetime_boundary_and_stopped():
    now = 1_000_000.0
    state = State(sessions=[SessionRecord("s", now - SESSION_MAX_SECONDS + 1, now)])
    assert sessions.within_lifetime(state, "s", now)
    assert not sessions.within_lifetime(state, "s", now + 1)
    assert not sessions.within_lifetime(state, "unknown", now)
    state.stopped = ["s"]
    assert not sessions.within_lifetime(state, "s", now)


# ---------------------------------------------------------------- lock


def test_a_real_permission_error_is_not_reported_as_a_held_lock(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(config.os, "open", deny)
    with pytest.raises(PermissionError), file_lock(tmp_path / "x.lock", timeout=0.1):
        pass
    assert not (tmp_path / "x.lock").exists()


def test_a_held_lock_times_out_with_a_kr_error(tmp_path):
    lock = tmp_path / "x.lock"
    lock.write_text("someone", encoding="utf-8")
    with pytest.raises(KrError, match="holding"), file_lock(lock, timeout=0.1):
        pass
    assert lock.read_text(encoding="utf-8") == "someone"  # not ours: left alone
    assert os.path.exists(lock)


# ---------------------------------------------------------------- Config.load


def write_raw(tmp_path, text):
    (tmp_path / "config.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("value,ok", [(59, False), (60, True), (28800, True), (28801, False)])
def test_idle_timeout_range_bounds(cfg_dir, value, ok):
    write_raw(cfg_dir, json.dumps({**GOOD, "idle_timeout": value}))
    if ok:
        assert Config.load().idle_timeout == value
    else:
        with pytest.raises(KrError, match="idle_timeout"):
            Config.load()


def test_missing_key_non_dict_and_corrupt_json_are_kr_errors(cfg_dir):
    bad = {k: v for k, v in GOOD.items() if k != "bucket"}
    write_raw(cfg_dir, json.dumps(bad))
    with pytest.raises(KrError):
        Config.load()
    write_raw(cfg_dir, "[1, 2]")
    with pytest.raises(KrError):
        Config.load()
    write_raw(cfg_dir, "{not json")
    with pytest.raises(KrError):
        Config.load()


def test_unknown_config_keys_are_ignored(cfg_dir):
    write_raw(cfg_dir, json.dumps({**GOOD, "future_option": 1}))
    assert Config.load().developer == "alice"


def test_wrong_typed_job_ids_are_dropped_exactly(cfg_dir, capsys):
    good = {"id": "ok", "session": "s", "mode": "run", "repo": None, "summary": "x", "started": 1.0}
    records = [good, {**good, "id": 1}, {**good, "session": 2}, {**good, "mode": None}, {**good, "repo": 3},
               {**good, "summary": 3}, {**good, "started": "1"}, {**good, "started": True}, "junk"]
    (cfg_dir / "state.json").write_text(json.dumps({"jobs": records}), encoding="utf-8")
    state = State.load()
    assert [j.id for j in state.jobs] == ["ok"]
    assert "ignored 8" in capsys.readouterr().err


def test_save_writes_the_new_job_and_sets_the_unreadable_file_aside(cfg_dir, monkeypatch):
    State(jobs=[job(1)]).save()
    path = cfg_dir / "state.json"
    real = type(path).read_text

    def unreadable(self, *args, **kwargs):
        if self == path:
            raise OSError("locked")
        return real(self, *args, **kwargs)

    state = State(jobs=[job(2)])
    with monkeypatch.context() as patch:
        patch.setattr(type(path), "read_text", unreadable)
        state.save()
    assert [j.id for j in State.load().jobs] == ["j2"]
    assert "j1" in (cfg_dir / "state.json.bad").read_text(encoding="utf-8")
