"""r4 laptop commands: resume without a pointless probe, status from S3, quicker fan polls, exec exit codes."""

from __future__ import annotations

import json
import time

import pytest
import test_commands as tc
from test_commands import BASE, JOB, FakeRemote, FakeS3, add_job, s3_job, use_remote, use_s3
from test_cost_controls import Clock
from test_exec_one_shell import IMPORT_OK, START_OK, OneShellRemote, block, setup, stream  # noqa: F401

from kiro_remote import commands as c
from kiro_remote.config import KrError, SessionRecord

ctx = tc.ctx  # fixture


@pytest.fixture(autouse=True)
def _no_runtime_flags_left_behind():
    """_NO_EXEC_RUN and friends are module state keyed by session id: leave them empty for the next test."""
    yield
    for flags in (c._NO_EXEC_RUN, c._NO_COMMIT_SPEC, c._NO_PATCH_SPEC):
        flags.clear()


class CountingRemote(FakeRemote):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.runs = 0

    def run(self, command, *a, **kw):
        self.runs += 1
        return super().run(command, *a, **kw)


def routes(ctx, monkeypatch, old, new):
    """ctx.remote answers `old` for the old session id and `new` for everything else."""
    monkeypatch.setattr(ctx, "remote", lambda sid: old if sid == old.session_id else new)


def age_session(ctx, sid, idle):
    now = time.time()
    ctx.state.sessions = [SessionRecord(id=sid, mode="run", started=now - idle - 600, last_used=now - idle)]
    ctx.state.session = None


# ------------------------------------------------------------------ resume


def test_resume_does_not_touch_a_session_kr_stopped(ctx, monkeypatch, capsys):
    add_job(ctx, session="sess-old")
    ctx.state.stopped.append("sess-old")
    old, new = CountingRemote("sess-old"), CountingRemote("sess-new")
    routes(ctx, monkeypatch, old, new)
    seen = {}
    real = ctx.work_session
    monkeypatch.setattr(ctx, "work_session", lambda **kw: (seen.update(kw), real(**kw))[1])
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.runs == 0 and old.commands == [] and not old.stopped  # no probe, no empty microVM
    assert seen == {"mode": "resume", "repo": "o/r"}
    assert json.loads(new.stdin[0])["resume_job"] == JOB
    assert "Starting in a new session" in capsys.readouterr().err


def test_resume_skips_the_probe_of_a_session_idle_past_its_timeout_with_nothing_unfinished(ctx, monkeypatch):
    add_job(ctx, session="sess-old")
    age_session(ctx, "sess-old", ctx.cfg.idle_timeout + c.RESUME_PROBE_GRACE_SECONDS + 60)
    use_s3(ctx, monkeypatch, FakeS3({f"{BASE}{JOB}/exit_code": "0"}))
    old, new = CountingRemote("sess-old"), CountingRemote("sess-new")
    routes(ctx, monkeypatch, old, new)
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.runs == 0 and len(new.stdin) == 1


def test_resume_keeps_the_probe_when_a_job_on_the_session_has_no_exit_code(ctx, monkeypatch):
    add_job(ctx, session="sess-old")
    age_session(ctx, "sess-old", ctx.cfg.idle_timeout + c.RESUME_PROBE_GRACE_SECONDS + 60)
    use_s3(ctx, monkeypatch, FakeS3({f"{BASE}other/spec.json": "{}"}))  # no exit_code anywhere
    old = CountingRemote("sess-old", run_replies=[(0, "/work/j\n")])
    routes(ctx, monkeypatch, old, CountingRemote("sess-new"))
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.runs == 1 and len(old.stdin) == 1  # probed, and the job started on the old session


def test_resume_keeps_the_probe_when_the_session_was_used_recently(ctx, monkeypatch):
    add_job(ctx, session="sess-old")
    age_session(ctx, "sess-old", ctx.cfg.idle_timeout + 60)  # past the timeout, inside the grace
    use_s3(ctx, monkeypatch, FakeS3({f"{BASE}{JOB}/exit_code": "0"}))
    old = CountingRemote("sess-old", run_replies=[(0, "/work/j\n")])
    routes(ctx, monkeypatch, old, CountingRemote("sess-new"))
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.runs == 1


def test_resume_keeps_the_probe_when_s3_cannot_be_read(ctx, monkeypatch):
    add_job(ctx, session="sess-old")
    age_session(ctx, "sess-old", ctx.cfg.idle_timeout + c.RESUME_PROBE_GRACE_SECONDS + 60)
    use_s3(ctx, monkeypatch, FakeS3(error_code="AccessDenied"))
    old = CountingRemote("sess-old", run_replies=[(0, "/work/j\n")])
    routes(ctx, monkeypatch, old, CountingRemote("sess-new"))
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert old.runs == 1


def test_the_workspace_gone_fallback_passes_the_repo_to_work_session(ctx, monkeypatch):
    add_job(ctx, session="sess-old")
    ctx.state.jobs[-1].started = 0.0  # no evidence either way: probed
    old = CountingRemote("sess-old", run_replies=[(1, 'x {"error": "no workspace"}')])
    routes(ctx, monkeypatch, old, CountingRemote("sess-new"))
    seen = {}
    real = ctx.work_session
    monkeypatch.setattr(ctx, "work_session", lambda **kw: (seen.update(kw), real(**kw))[1])
    assert c.cmd_resume(ctx, "abcd", "more", None, True) == 0
    assert seen == {"mode": "resume", "repo": "o/r"}


# ------------------------------------------------------------------ status


def test_status_reads_s3_first_and_leaves_a_fresh_session_alone(ctx, monkeypatch):
    ctx.state.touch_session("sess-live-123456")
    fake = use_s3(ctx, monkeypatch, FakeS3(s3_job(JOB, code=0)))
    remote = use_remote(ctx, monkeypatch, CountingRemote("sess-live-123456", json_replies=[[]]))
    assert c.cmd_status(ctx) == 0
    assert fake.gets and remote.runs == 0 and remote.commands == []


def test_status_asks_the_session_when_a_new_local_job_is_missing_from_s3(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-live-123456")
    add_job(ctx, job_id="j20990101-000000-aaaaaa", session="sess-live-123456")  # an old image: no live copy yet
    use_s3(ctx, monkeypatch, FakeS3(s3_job("j20200101-000000-bbbbbb", code=0)))
    row = {"id": "j20990101-000000-aaaaaa", "state": "running", "mode": "run", "started_at": time.time(),
           "repo": "o/r", "summary": "new"}
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[[row]]))
    assert c.cmd_status(ctx) == 0
    assert remote.commands == [f"{c.KR_REMOTE} status"]
    assert "aaaaaa"[-4:] in capsys.readouterr().out


# ------------------------------------------------------------------ fan --stop-when-done


def test_stop_when_done_polls_after_1_1_2_then_3_seconds(ctx, monkeypatch):
    ctx.state.touch_session("sess-fan-aaaaaa")
    remote = FakeRemote("sess-fan-aaaaaa")
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    add_job(ctx, job_id="j1", session="sess-fan-aaaaaa")

    def on_sleep(n, clock):
        if n == 5:
            s3.objects[f"{BASE}j1/exit_code"] = "0"

    clock = Clock(monkeypatch, on_sleep)
    assert c._stop_when_done(ctx, remote, ["j1"], 10) == 0
    assert clock.sleeps[:5] == [1.0, 1.0, 2.0, 3.0, 3.0]
    assert c.FAN_POLL_SECONDS == 3


# ------------------------------------------------------------------ exec


def test_a_refused_start_followed_by_a_drop_is_an_error_not_a_started_job(setup, monkeypatch):  # noqa: F811
    refusal = json.dumps({"ok": False, "reason": "bad", "error": "x"})
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[IMPORT_OK + "\n" + refusal + "\n"],
                                                  error=KrError("dropped")))
    monkeypatch.setattr(c, "_job_states", lambda ctx_, remote, ids: {ids[0]: "absent"})
    monkeypatch.setattr(c, "follow", lambda *a, **k: pytest.fail("there is no job to follow"))
    with pytest.raises(KrError, match="^x$"):
        c.cmd_exec(setup, "true", False, False, [], False)
    assert setup.state.jobs == []  # discard_job ran


def test_ctrl_c_after_the_job_finished_returns_its_real_exit_code(setup, monkeypatch, capsys):  # noqa: F811
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"x\n"), "__KR_END__ 2 3\n")
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out], error=KeyboardInterrupt()))
    monkeypatch.setattr(c, "follow", lambda r, j, keep_following=True, reader=None: reader.exit)
    assert c.cmd_exec(setup, "false", False, False, [], False) == 3
    assert "Stopped watching" not in capsys.readouterr().err


def test_ctrl_c_while_the_job_still_runs_returns_130(setup, monkeypatch, capsys):  # noqa: F811
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"x\n"))
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out], error=KeyboardInterrupt()))
    monkeypatch.setattr(c, "follow", lambda *a, **k: pytest.fail("must not reattach"))
    assert c.cmd_exec(setup, "sleep 9", False, False, [], False) == 130
    assert "Stopped watching" in capsys.readouterr().err
