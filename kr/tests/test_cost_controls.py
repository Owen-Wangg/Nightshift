"""Tests for session tracking, `kr sessions`, `kr stop --all` and `kr fan --stop-when-done`."""

from __future__ import annotations

import json
import time

import pytest
import test_commands as tc
from botocore.exceptions import EndpointConnectionError
from test_commands import BASE, FakeRemote, FakeS3, add_job, fan_file, use_remote, use_s3

from kiro_remote import commands as c
from kiro_remote import sessions as sess
from kiro_remote.cli import main
from kiro_remote.config import SessionRecord, State, config_dir

NOW = 1_000_000.0

ctx = tc.ctx  # fixtures shared with test_commands.py
exec_setup = tc.exec_setup


def write_state(data):
    (config_dir() / "state.json").write_text(json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------ tracking in state.json


def test_touch_session_records_id_mode_and_times(ctx):
    ctx.state.touch_session("sess-a", "exec")
    ctx.state.save()
    [record] = State.load().sessions
    assert (record.id, record.mode) == ("sess-a", "exec")
    assert record.started > 0 and record.last_used >= record.started


def test_touching_again_keeps_the_start_and_mode_and_moves_last_used(ctx):
    ctx.state.sessions.append(SessionRecord("sess-a", 100.0, 100.0, "fan"))
    ctx.state.touch_session("sess-a", "run")
    [record] = ctx.state.sessions
    assert (record.started, record.mode) == (100.0, "fan") and record.last_used > 100.0


def test_every_command_that_starts_a_session_tracks_it(ctx, monkeypatch, tmp_path):
    use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(ctx, "remote", lambda sid: FakeRemote(sid))
    monkeypatch.setattr(c, "resolve_repo", lambda *a: type("R", (), {"slug": "o/r", "to_json": lambda s: {}})())
    c.cmd_run(ctx, "do it", "o/r", None, None, True, True)
    c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, True)
    modes = [record.mode for record in State.load().sessions]
    assert modes == ["run", "fan"]


def test_attach_and_sh_track_their_mode(ctx, monkeypatch):
    monkeypatch.setattr(ctx, "remote", lambda sid: FakeRemote(sid))
    c.cmd_attach(ctx, None, True)
    c.cmd_sh(ctx, "ls")  # reuses the attach session, so its mode stays
    assert [r.mode for r in State.load().sessions] == ["other"]


def test_exec_tracks_its_session_as_exec(ctx, exec_setup):
    assert c.cmd_exec(ctx, "make", True, False, [], True) == 0
    assert [r.mode for r in State.load().sessions] == ["exec"]


def test_a_new_session_does_not_lose_track_of_the_old_one(ctx):
    ctx.work_session()
    first = ctx.state.session
    ctx.work_session(new=True)
    assert {r.id for r in State.load().sessions} == {first, ctx.state.session}


def test_a_short_lived_session_is_tracked_until_it_is_stopped(ctx, monkeypatch):
    temporary = FakeRemote("sess-temp-123456")
    monkeypatch.setattr(ctx, "remote", lambda sid: temporary)
    with ctx.tool_session():
        assert [r.id for r in State.load().sessions] == ["sess-temp-123456"]
    assert State.load().sessions == []


def test_a_short_lived_session_that_cannot_be_stopped_stays_tracked(ctx, monkeypatch):
    temporary = FakeRemote("sess-temp-123456")
    temporary.stop = lambda: (_ for _ in ()).throw(RuntimeError("denied"))
    monkeypatch.setattr(ctx, "remote", lambda sid: temporary)
    with ctx.tool_session():
        pass
    assert [r.id for r in State.load().sessions] == ["sess-temp-123456"]


def test_stop_forgets_the_tracked_session(ctx, monkeypatch):
    ctx.work_session()
    sid = ctx.state.session
    use_remote(ctx, monkeypatch, FakeRemote(sid))
    assert c.cmd_stop(ctx, None) == 0
    assert State.load().sessions == []


def test_a_forgotten_session_is_not_brought_back_by_another_process(ctx):
    ctx.state.touch_session("sess-a")
    ctx.state.save()
    stale = State.load()
    other = State.load()
    other.forget_session("sess-a")
    other.save()
    stale.save()
    assert State.load().sessions == []


def test_save_merges_sessions_of_concurrent_processes(ctx):
    first, second = State.load(), State.load()
    first.track_session("sess-a", "run", 10.0)
    second.track_session("sess-b", "exec", 20.0)
    first.save()
    second.save()
    assert {r.id for r in State.load().sessions} == {"sess-a", "sess-b"}
    later = State.load()
    later.track_session("sess-a", "run", 50.0)
    later.save()
    assert {r.id: r.last_used for r in State.load().sessions}["sess-a"] == 50.0


def test_discarding_a_job_keeps_the_session_records(ctx):
    ctx.state.touch_session("sess-a")
    add_job(ctx)
    ctx.state.save()
    ctx.state.discard_job("j20260101-000000-abcd")
    assert [r.id for r in State.load().sessions] == ["sess-a"]


def test_old_state_files_without_sessions_still_load(ctx):
    write_state({"session": "sess-old", "session_used": 123.0, "jobs": [], "stopped": ["x"]})
    state = State.load()
    assert (state.session, state.session_used, state.stopped) == ("sess-old", 123.0, ["x"])
    assert [(r.id, r.last_used) for r in state.sessions] == [("sess-old", 123.0)]


def test_an_old_stopped_current_session_is_not_tracked(ctx):
    write_state({"session": "sess-old", "session_used": 1, "stopped": ["sess-old"]})
    assert State.load().sessions == []


def test_old_files_keep_their_fields_after_a_save(ctx):
    write_state({"session": "sess-old", "session_used": 123.0, "jobs": [], "stopped": []})
    State.load().save()
    data = json.loads((config_dir() / "state.json").read_text())
    assert {"session", "session_used", "jobs", "stopped", "sessions"} <= data.keys()
    assert data["session"] == "sess-old" and data["sessions"][0]["id"] == "sess-old"


@pytest.mark.parametrize("sessions", [
    "text", 5, None, [None, 3, "x", {}, {"id": 4}, {"id": "ok", "started": "bad", "last_used": None, "mode": 9}],
])
def test_garbled_sessions_are_tolerated(ctx, sessions):
    write_state({"sessions": sessions})
    state = State.load()
    assert all(isinstance(r.id, str) for r in state.sessions)
    if isinstance(sessions, list):
        [record] = state.sessions
        assert (record.id, record.started, record.last_used, record.mode) == ("ok", 0.0, 0.0, "other")


def test_corrupt_state_files_are_set_aside_and_start_empty(ctx):
    (config_dir() / "state.json").write_text("{not json", encoding="utf-8")
    assert State.load().sessions == []
    assert (config_dir() / "state.json.bad").exists()


def test_duplicate_session_records_collapse(ctx):
    write_state({"sessions": [{"id": "a", "started": 1, "last_used": 2, "mode": "run"},
                              {"id": "a", "started": 5, "last_used": 6, "mode": "fan"}]})
    assert [(r.id, r.started) for r in State.load().sessions] == [("a", 1.0)]


def test_unknown_modes_are_stored_as_other(ctx):
    ctx.state.track_session("sess-a", "weird")
    assert ctx.state.sessions[0].mode == "other"


# ------------------------------------------------------------------ kr sessions


def test_duration_formats():
    assert [sess.duration(s) for s in (-5, 45, 720, 11100, 3 * 86400)] == ["0s", "45s", "12m", "3h05m", "3d"]


def test_probably_alive_uses_the_idle_timeout_and_the_session_limit():
    fresh = SessionRecord("a", NOW - 600, NOW - 60)
    assert sess.probably_alive(fresh, 3600, NOW)
    assert not sess.probably_alive(SessionRecord("a", NOW - 9000, NOW - 3600), 3600, NOW)
    assert not sess.probably_alive(SessionRecord("a", NOW - 9 * 3600, NOW - 10), 3600, NOW)  # past 8 h
    assert not sess.probably_alive(SessionRecord("a", 0, 0), 3600, NOW)
    assert sess.probably_alive(SessionRecord("a", NOW - 900, NOW - 3540), 3600, NOW) is False  # idle 3540 s = timeout minus the 60 s margin


def test_sessions_lists_age_idle_and_state(ctx, capsys):
    now = time.time()
    ctx.state.sessions = [SessionRecord("sess-live-0001", now - 7200, now - 120, "fan"),
                          SessionRecord("sess-gone-0002", now - 90000, now - 80000, "exec"),
                          SessionRecord("sess-unknown-3", 0, 0, "other")]
    ctx.state.touch_session("sess-live-0001")
    ctx.state.sessions[0].last_used = now - 120
    ctx.state.save()
    assert sess.cmd_sessions(ctx) == 0
    lines = capsys.readouterr().out.splitlines()
    live = next(line for line in lines if "sess-live-0001" in line)
    gone = next(line for line in lines if "sess-gone-0002" in line)
    unknown = next(line for line in lines if "sess-unknown-3" in line)
    assert live.startswith("*") and "fan" in live and "2h00m" in live and "2m" in live and "probably alive" in live
    assert "exec" in gone and "probably ended" in gone and "1d" not in gone and "25h" in gone
    assert "?" in unknown and "probably ended" in unknown
    assert lines.index(live) < lines.index(gone)  # most recently used first


def test_sessions_with_nothing_tracked(ctx, capsys):
    assert sess.cmd_sessions(ctx) == 0
    assert "No sessions tracked" in capsys.readouterr().out


def test_cli_sessions_command(ctx, monkeypatch, capsys):
    monkeypatch.setattr(c, "make_session", lambda *a: ctx.boto)
    ctx.state.touch_session("sess-cli-000001")
    ctx.state.save()
    assert main(["sessions"]) == 0
    assert "sess-cli-000001" in capsys.readouterr().out


# ------------------------------------------------------------------ kr stop --all


def tracked(ctx, *ids):
    for sid in ids:
        ctx.state.track_session(sid, "run")
    ctx.state.save()


def remotes(ctx, monkeypatch, **behaviour):
    made = {}

    def make(sid):
        remote = made.setdefault(sid, FakeRemote(sid))
        if sid in behaviour and isinstance(behaviour[sid], Exception):
            remote.stop = lambda: (_ for _ in ()).throw(behaviour[sid])
        elif sid in behaviour:
            remote.stop_result = behaviour[sid]
        return remote

    monkeypatch.setattr(ctx, "remote", make)
    return made


def test_stop_all_stops_every_tracked_session_and_forgets_them(ctx, monkeypatch, capsys):
    tracked(ctx, "sess-aaaaaa111111", "sess-bbbbbb222222")
    ctx.state.touch_session("sess-bbbbbb222222")
    ctx.state.save()
    made = remotes(ctx, monkeypatch)
    assert c.cmd_stop(ctx, None, all_sessions=True) == 0
    assert all(r.stopped for r in made.values()) and len(made) == 2
    err = capsys.readouterr().err
    assert "...111111: stopped" in err and "...222222: stopped" in err
    state = State.load()
    assert state.sessions == [] and state.session is None


def test_stop_all_continues_past_a_failure_and_exits_non_zero(ctx, monkeypatch, capsys):
    tracked(ctx, "sess-aaaaaa111111", "sess-bbbbbb222222", "sess-cccccc333333")
    made = remotes(ctx, monkeypatch, **{"sess-bbbbbb222222": RuntimeError("denied")})
    assert c.cmd_stop(ctx, None, all_sessions=True) == 1
    assert made["sess-aaaaaa111111"].stopped and made["sess-cccccc333333"].stopped
    err = capsys.readouterr().err
    assert "...222222: FAILED to stop: denied" in err and "1 of 3" in err
    assert [r.id for r in State.load().sessions] == ["sess-bbbbbb222222"]  # kept, so it can be retried


def test_stop_all_reports_sessions_that_already_ended(ctx, monkeypatch, capsys):
    tracked(ctx, "sess-aaaaaa111111")
    remotes(ctx, monkeypatch, **{"sess-aaaaaa111111": False})
    assert c.cmd_stop(ctx, None, all_sessions=True) == 0
    assert "...111111: had already ended" in capsys.readouterr().err
    assert State.load().sessions == []


def test_stop_all_skips_sessions_already_stopped(ctx, monkeypatch):
    tracked(ctx, "sess-aaaaaa111111")
    write_state({"sessions": [{"id": "sess-aaaaaa111111", "started": 1, "last_used": 1, "mode": "run"}],
                 "stopped": ["sess-aaaaaa111111"]})
    made = remotes(ctx, monkeypatch)
    assert c.cmd_stop(ctx, None, all_sessions=True) == 0
    assert made == {}


def test_stop_all_with_nothing_tracked(ctx, monkeypatch, capsys):
    made = remotes(ctx, monkeypatch)
    assert c.cmd_stop(ctx, None, all_sessions=True) == 0
    assert made == {} and "No tracked sessions" in capsys.readouterr().err


def test_stop_all_still_succeeds_when_the_state_cannot_be_saved(ctx, monkeypatch, capsys):
    tracked(ctx, "sess-aaaaaa111111")
    remotes(ctx, monkeypatch)

    def broken(self):
        raise OSError("disk full")

    monkeypatch.setattr(State, "save", broken)
    assert c.cmd_stop(ctx, None, all_sessions=True) == 0
    assert "couldn't update the local state: disk full" in capsys.readouterr().err


def test_stop_all_and_session_together_are_refused(ctx):
    with pytest.raises(c.KrError, match="either --all or --session"):
        c.cmd_stop(ctx, "sess-x", all_sessions=True)


def test_cli_stop_all_reaches_cmd_stop(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(c, "cmd_stop", lambda context, session, all_sessions=False: seen.append((session, all_sessions)) or 0)
    assert main(["stop", "--all"]) == 0 and main(["stop"]) == 0 and main(["stop", "--session", "s"]) == 0
    assert seen == [(None, True), (None, False), ("s", False)]


def test_plain_stop_still_stops_only_the_current_session(ctx, monkeypatch):
    tracked(ctx, "sess-aaaaaa111111", "sess-bbbbbb222222")
    ctx.state.touch_session("sess-bbbbbb222222")
    made = remotes(ctx, monkeypatch)
    assert c.cmd_stop(ctx, None) == 0
    assert list(made) == ["sess-bbbbbb222222"]
    assert [r.id for r in State.load().sessions] == ["sess-aaaaaa111111"]


# ------------------------------------------------------------------ kr fan --stop-when-done


class Clock:
    """Replaces time.sleep and time.monotonic so polling tests run instantly."""

    def __init__(self, monkeypatch, on_sleep=None):
        self.now = 0.0
        self.sleeps: list[float] = []
        self.on_sleep = on_sleep
        # Patch the name inside commands only: other threads (the console tests') use the real time module.
        clock = self

        class FakeTime:
            monotonic = staticmethod(lambda: clock.now)
            sleep = staticmethod(clock.sleep)

            def __getattr__(self, name):
                return getattr(time, name)

        monkeypatch.setattr(c, "time", FakeTime())

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(len(self.sleeps), self)


def fan_jobs(ctx):
    return [job.id for job in State.load().jobs]


def start_fan(ctx, monkeypatch, tmp_path, remote=None, **kwargs):
    """Run kr fan with S3 that reports jobs finished once finish() is called. Returns (result, remote, s3)."""
    ctx.state.touch_session("sess-fan-aaaaaa")  # work_session reuses the current session
    remote = use_remote(ctx, monkeypatch, remote or FakeRemote("sess-fan-aaaaaa"))
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    return remote, s3


def finish(s3, job_id, code="0"):
    s3.objects[f"{BASE}{job_id}/exit_code"] = code


def test_stop_when_done_waits_for_every_job_then_stops_the_fan_session(ctx, monkeypatch, tmp_path, capsys):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    ids = []

    def on_sleep(n, clock):
        ids[:] = fan_jobs(ctx)
        finish(s3, ids[0])
        if n >= 2:
            finish(s3, ids[1], "1")

    clock = Clock(monkeypatch, on_sleep)
    # job b exits 1: the session is still stopped, but kr reports the failure
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert clock.sleeps == [c.FAN_POLL_SECONDS, c.FAN_POLL_SECONDS, c.FAN_GRACE_SECONDS]
    assert remote.stopped
    err = capsys.readouterr().err
    assert "All jobs finished; 1 failed" in err and "Stopped session ...aaaaaa" in err
    state = State.load()
    assert state.session is None and state.sessions == []


def test_stop_when_done_waits_a_grace_period_before_stopping(ctx, monkeypatch, tmp_path):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    stopped_at = []
    remote.stop = lambda: stopped_at.append(list(clock.sleeps)) or True
    clock = Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert stopped_at == [[c.FAN_POLL_SECONDS, c.FAN_GRACE_SECONDS]]
    assert c.FAN_GRACE_SECONDS == 20


def test_a_job_is_only_called_dead_when_two_polls_agree(ctx, monkeypatch, tmp_path):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)

    def late_exit(n, clock):  # the S3 copy of exit_code arrives after the first stale verdict
        if n == 1:
            [finish(s3, j) for j in fan_jobs(ctx)]

    record = ctx.record
    monkeypatch.setattr(ctx, "record", lambda *a: (record(*a), setattr(ctx.state.jobs[-1], "started", time.time() - 7200)))
    Clock(monkeypatch, late_exit)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.stopped


def test_the_grace_wait_runs_to_the_log_settle_window_after_the_exit_code(ctx, monkeypatch):
    s3 = use_s3(ctx, monkeypatch, FakeS3({f"{BASE}j1/exit_code": "0"}))
    s3.modified = time.time() - 45
    assert 14 <= c._grace_seconds(ctx, ["j1"]) <= 15.5  # float math, a few ms of drift
    s3.modified = time.time() - 600
    assert c._grace_seconds(ctx, ["j1"]) == 0
    s3.modified = None
    assert c._grace_seconds(ctx, ["j1"]) == c.FAN_GRACE_SECONDS


def test_stop_when_done_ignores_a_crashed_job_of_the_session(ctx, monkeypatch, tmp_path, capsys):
    # An older job on this session has no exit_code and its heartbeat stopped an hour ago.
    add_job(ctx, "j20250101-000000-dead", session="sess-fan-aaaaaa")
    ctx.state.jobs[-1].started = time.time() - 7200
    ctx.state.save()
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    s3.objects[f"{BASE}j20250101-000000-dead/heartbeat"] = str(int(time.time()) - 3600)
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx) if "dead" not in j])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.stopped


def test_stop_when_done_keeps_waiting_for_an_other_job_with_a_fresh_heartbeat(ctx, monkeypatch, tmp_path):
    add_job(ctx, "j20250101-000000-busy", session="sess-fan-aaaaaa")
    ctx.state.jobs[-1].started = time.time() - 7200
    ctx.state.save()
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    s3.objects[f"{BASE}j20250101-000000-busy/heartbeat"] = str(int(time.time()) - 5)
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx) if "busy" not in j])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert not remote.stopped


def test_stop_when_done_gives_up_on_a_job_whose_heartbeat_is_long_stale(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    clock = Clock(monkeypatch)
    record = ctx.record

    def record_as_started_two_hours_ago(*args):
        record(*args)
        ctx.state.jobs[-1].started = time.time() - 7200  # never produced a heartbeat

    monkeypatch.setattr(ctx, "record", record_as_started_two_hours_ago)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert clock.sleeps == [c.FAN_POLL_SECONDS]  # gave up at the second poll (one to confirm), not after 450 minutes
    assert not remote.stopped
    err = capsys.readouterr().err
    assert "looks dead" in err and "kr stop --session sess-fan-aaaaaa" in err


def test_ctrl_c_while_starting_records_the_jobs_that_did_start(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)

    def start_then_interrupt(remote_, jobs):
        raise KeyboardInterrupt

    monkeypatch.setattr(c, "_start_many", start_then_interrupt)
    remote.json_replies = [[{"id": "x"}]]
    monkeypatch.setattr(c, "_job_states", lambda ctx_, r, ids: {ids[0]: "started", **dict.fromkeys(ids[1:], "absent")})
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False) == 130
    assert len(State.load().jobs) == 1 and not remote.stopped
    err = capsys.readouterr().err
    assert "Started 1 of 2 jobs" in err and "kr stop --session sess-fan-aaaaaa" in err


def test_ctrl_c_while_waking_the_session_prints_how_to_stop(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    remote.wake = lambda: (_ for _ in ()).throw(KeyboardInterrupt)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 130
    assert State.load().jobs == []
    assert "kr stop --session sess-fan-aaaaaa" in capsys.readouterr().err


def test_stop_when_done_reads_only_exit_code_files_and_starts_no_extra_session(ctx, monkeypatch, tmp_path):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True)
    assert s3.gets and all(key.endswith(("/exit_code", "/exit_code-live")) for key in s3.gets)
    assert remote.commands == [f"{c.KR_REMOTE} start-many"]


def test_stop_when_done_does_not_stop_while_a_job_runs_and_times_out(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    clock = Clock(monkeypatch)
    code = c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True,
                     timeout_minutes=2)
    assert code == 1 and not remote.stopped
    assert sum(clock.sleeps) == 120  # the last sleep is shortened to the deadline
    err = capsys.readouterr().err
    assert "Timed out after 2 min" in err and "kr stop --session sess-fan-aaaaaa" in err
    assert State.load().session == "sess-fan-aaaaaa"


def test_the_default_timeout_is_the_seven_and_a_half_hour_job_limit(ctx, monkeypatch, tmp_path):
    start_fan(ctx, monkeypatch, tmp_path)
    clock = Clock(monkeypatch)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert sum(clock.sleeps) == 27000 and c.FAN_TIMEOUT_MINUTES == 450


def test_ctrl_c_while_waiting_leaves_the_session_running_and_asks_nothing(ctx, monkeypatch, tmp_path, capsys):
    remote, _ = start_fan(ctx, monkeypatch, tmp_path)
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("must not ask"))

    def interrupt(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(c, "time", type("T", (), {"sleep": staticmethod(interrupt), "monotonic": staticmethod(time.monotonic),
                                                 "time": staticmethod(time.time), "strftime": staticmethod(time.strftime),
                                                 "gmtime": staticmethod(time.gmtime)}))
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 130
    assert not remote.stopped
    err = capsys.readouterr().err
    assert "Stopped waiting." in err and "kr stop --session sess-fan-aaaaaa" in err


def test_stop_when_done_leaves_the_session_when_s3_keeps_failing(ctx, monkeypatch, tmp_path, capsys):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    s3.error_code = "AccessDenied"
    Clock(monkeypatch)
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    assert not remote.stopped
    assert "Gave up after 5 failed reads" in capsys.readouterr().err


def test_a_transient_s3_error_does_not_end_the_wait(ctx, monkeypatch, tmp_path):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    real = c._s3_text
    calls = []

    def flaky(client, bucket, key):
        calls.append(key)
        if len(calls) <= 2:
            raise EndpointConnectionError(endpoint_url="x")
        return real(client, bucket, key)

    monkeypatch.setattr(c, "_s3_text", flaky)
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.stopped


def test_stop_when_done_keeps_the_session_when_the_stop_fails(ctx, monkeypatch, tmp_path, capsys):
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    remote.stop = lambda: (_ for _ in ()).throw(RuntimeError("denied"))
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 1
    err = capsys.readouterr().err
    assert "Couldn't stop the session: denied" in err and "kr stop --session sess-fan-aaaaaa" in err
    assert State.load().session == "sess-fan-aaaaaa"


def test_stop_when_done_does_not_stop_a_session_with_another_running_job(ctx, monkeypatch, tmp_path, capsys):
    ctx.state.touch_session("sess-fan-aaaaaa")
    add_job(ctx, "j20250101-000000-old1", session="sess-fan-aaaaaa")
    ctx.state.save()
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx) if "old1" not in j])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert not remote.stopped
    err = capsys.readouterr().err
    assert "Another job on this session may still be running (j20250101-000000-old1)" in err
    assert "kr stop --session sess-fan-aaaaaa" in err


def test_stop_when_done_stops_when_the_other_job_on_the_session_has_finished(ctx, monkeypatch, tmp_path):
    ctx.state.touch_session("sess-fan-aaaaaa")
    add_job(ctx, "j20250101-000000-old1", session="sess-fan-aaaaaa")
    ctx.state.save()
    remote, s3 = start_fan(ctx, monkeypatch, tmp_path)
    finish(s3, "j20250101-000000-old1")
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True) == 0
    assert remote.stopped


def test_stop_when_done_never_stops_or_waits_on_jobs_of_other_sessions(ctx, monkeypatch, tmp_path):
    add_job(ctx, "j20250101-000000-othr", session="sess-someone-else")
    ctx.state.track_session("sess-someone-else", "run")
    ctx.state.save()
    stopped = []
    made = {}

    def make(sid):
        made[sid] = FakeRemote(sid)
        made[sid].stop = lambda sid=sid: stopped.append(sid) or True
        return made[sid]

    monkeypatch.setattr(ctx, "remote", make)
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx) if "othr" not in j])
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, True, stop_when_done=True) == 0
    assert len(stopped) == 1 and "sess-someone-else" not in stopped
    assert [r.id for r in State.load().sessions] == ["sess-someone-else"]


def test_unconfirmed_jobs_prevent_the_automatic_stop(ctx, monkeypatch, tmp_path, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-fan-aaaaaa", run_replies=[(2, "Couldn't start the command"), (0, "")]))
    use_s3(ctx, monkeypatch, FakeS3())
    monkeypatch.setattr(c, "_job_states", lambda *a: dict.fromkeys(a[2], "unknown"))
    monkeypatch.setattr(c, "_start_many", lambda *a: (_ for _ in ()).throw(RuntimeError("dropped")))
    Clock(monkeypatch, lambda *a: pytest.fail("must not wait"))
    with pytest.raises(c.KrError, match="could not be confirmed"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True)
    assert not remote.stopped
    assert "Not stopping the session automatically" in capsys.readouterr().err


def test_failed_starts_still_wait_for_and_stop_after_the_started_jobs(ctx, monkeypatch, tmp_path):
    ctx.state.touch_session("sess-fan-aaaaaa")
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-fan-aaaaaa"))
    remote.start_many_errors = {"1": "boom"}
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    Clock(monkeypatch, lambda n, clock: [finish(s3, j) for j in fan_jobs(ctx)])
    with pytest.raises(c.KrError, match="1 of 2 jobs did not start"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\nb\n"), "o/r", None, None, False, stop_when_done=True)
    assert remote.stopped


def test_fan_without_the_flag_does_not_wait_or_stop(ctx, monkeypatch, tmp_path, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    monkeypatch.setattr(c, "time", type("T", (), {"sleep": staticmethod(lambda s: pytest.fail("must not wait")),
                                                 "monotonic": staticmethod(time.monotonic), "time": staticmethod(time.time),
                                                 "strftime": staticmethod(time.strftime), "gmtime": staticmethod(time.gmtime)}))
    assert c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False) == 0
    assert not remote.stopped and "When they finish: kr stop" in capsys.readouterr().err


def test_timeout_needs_the_flag_and_must_be_positive(ctx, tmp_path):
    with pytest.raises(c.KrError, match="only applies together with --stop-when-done"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, timeout_minutes=5)
    with pytest.raises(c.KrError, match="more than 0 minutes"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True, timeout_minutes=0)


def test_cli_passes_stop_when_done_and_timeout_to_fan(ctx, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(c, "cmd_fan", lambda *a, **k: seen.update(k) or 0)
    assert main(["fan", "p.txt", "--stop-when-done", "--timeout", "90"]) == 0
    assert seen["stop_when_done"] is True and seen["timeout_minutes"] == 90
    seen.clear()
    assert main(["fan", "p.txt"]) == 0
    assert "stop_when_done" not in seen and "timeout_minutes" not in seen


def test_within_lifetime_is_false_for_a_session_kr_stopped():
    from kiro_remote.config import JobRecord
    from kiro_remote.sessions import within_lifetime

    state = State()
    state.add_job(JobRecord(id="j1", session="S1", mode="run", repo=None, summary="", started=time.time()))
    assert within_lifetime(state, "S1", time.time())
    state.forget_session("S1")
    assert not within_lifetime(state, "S1", time.time())
