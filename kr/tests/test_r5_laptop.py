"""r5 laptop: merge Ctrl+C after a finished merge, an interruptible doctor probe, status without a wasted S3 listing,
a quicker first wake retry, and the microVM wake that starts while the git probe still runs."""

from __future__ import annotations

import threading
import time
import types

import pytest
import test_commands as tc
from test_commands import FakeRemote, FakeS3, add_job, s3_job, use_remote, use_s3
from test_merge_fast import RESULT, _setup

from kiro_remote import commands as c
from kiro_remote import doctor
from kiro_remote import merge as m
from kiro_remote.config import SessionRecord

ctx = tc.ctx  # fixture


# ------------------------------------------------------------------ merge Ctrl+C


def _merge(monkeypatch, *, exit_code, interrupt_in_import):
    context, _remote, seen = _setup(monkeypatch, None, recorded=True)
    saves = []
    context.state.save = lambda: saves.append(1)
    original = c._import_changes

    def imp(ctx_, remote_, root, job_id, repo, history, *a, **k):
        original(ctx_, remote_, root, job_id, repo, history, *a, **k)
        if interrupt_in_import:
            shell = c._ONESHELL.get()
            shell.interrupted = True
            shell.reader.exit = exit_code

    monkeypatch.setattr(c, "_import_changes", imp)
    return context, saves, seen


def test_ctrl_c_after_the_merge_finished_returns_its_real_result(monkeypatch, capsys):
    context, saves, _seen = _merge(monkeypatch, exit_code=0, interrupt_in_import=True)
    assert m.cmd_merge(context, ["agent/*"], "main", "agent/integration-x", "t", False, None) == 0
    out = capsys.readouterr()
    assert "Stopped watching" not in out.err
    assert saves  # the state was saved on the normal path


def test_ctrl_c_while_the_merge_runs_returns_130_and_saves_state(monkeypatch, capsys):
    context, saves, _seen = _merge(monkeypatch, exit_code=None, interrupt_in_import=True)
    assert m.cmd_merge(context, ["agent/*"], "main", "agent/integration-x", "t", False, None) == 130
    assert "Stopped watching" in capsys.readouterr().err
    assert saves


# ------------------------------------------------------------------ doctor probe


def test_probe_join_uses_short_slices_and_ends_a_temporary_session_on_ctrl_c(monkeypatch):
    stopped, forgotten = [], []
    release = threading.Event()
    gate = threading.Event()

    class Remote:
        session_id = "sess-temp-1234567"
        _woken = True

        def run_json(self, command):
            gate.set()
            release.wait(5)
            return {}

        def stop(self):
            stopped.append(self.session_id)

    class State:
        session = "sess-other"

        def forget_session(self, sid):
            forgotten.append(sid)

        def save(self):
            pass

    class FakeCtx:
        def __init__(self, *a):
            self.state = State()

        def tool_session(self):
            import contextlib

            @contextlib.contextmanager
            def cm():
                yield Remote()
            return cm()

    monkeypatch.setattr(c, "Context", FakeCtx)
    timeouts = []
    real_join = threading.Thread.join

    def join(self, timeout=None):
        timeouts.append(timeout)
        if timeout is not None and len(timeouts) == 2:
            raise KeyboardInterrupt
        return real_join(self, timeout)

    monkeypatch.setattr(threading.Thread, "join", join)
    probe = doctor._start_runtime_probe(None, None)
    assert gate.wait(5)
    try:
        with pytest.raises(KeyboardInterrupt):
            probe()
    finally:
        release.set()
    assert timeouts and all(t is not None for t in timeouts[:2])  # never an untimed join in the wait loop
    assert stopped == ["sess-temp-1234567"] and forgotten == ["sess-temp-1234567"]


def test_end_temporary_leaves_the_users_own_session_alone():
    remote = types.SimpleNamespace(session_id="mine", stop=lambda: pytest.fail("must not stop it"), _woken=True)
    doctor._end_temporary({"remote": remote, "ctx": object(), "before": "mine"})
    doctor._end_temporary({})


def test_untimed_joins_are_gone_from_the_command_paths():
    seen = []
    thread = threading.Thread(target=lambda: None)
    thread.start()
    real = thread.join
    thread.join = lambda timeout=None: (seen.append(timeout), real(timeout))[1]  # type: ignore[method-assign]
    c._join_thread(thread)
    assert all(t is not None for t in seen)


# ------------------------------------------------------------------ status


def test_status_skips_the_s3_listing_for_a_job_started_under_a_minute_ago(ctx, monkeypatch):
    ctx.state.touch_session("sess-live-123456")
    add_job(ctx, job_id="j20990101-000000-aaaaaa", session="sess-live-123456")
    fake = use_s3(ctx, monkeypatch, FakeS3(s3_job("j20200101-000000-bbbbbb", code=0)))
    row = {"id": "j20990101-000000-aaaaaa", "state": "running", "mode": "run", "started_at": time.time(),
           "repo": "o/r", "summary": "new"}
    use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[[row]]))
    assert c.cmd_status(ctx) == 0
    assert fake.gets == [] and not getattr(fake, "lists", [])


def test_a_job_confirmed_absent_from_s3_is_not_asked_about_twice(ctx, monkeypatch):
    ctx.state.touch_session("sess-live-123456")
    add_job(ctx, job_id="j20990101-000000-aaaaaa", session="sess-live-123456")
    ctx.state.jobs[-1].started = time.time() - 3600  # old enough for the S3 listing
    use_s3(ctx, monkeypatch, FakeS3(s3_job("j20200101-000000-bbbbbb", code=0)))
    lives = []

    def remote_for(sid):
        r = FakeRemote(sid, json_replies=[[], []])
        lives.append(r)
        return r

    monkeypatch.setattr(ctx, "remote", remote_for)
    assert c.cmd_status(ctx) == 0
    assert c.cmd_status(ctx) == 0
    assert len(lives) == 1 and lives[0].commands == [f"{c.KR_REMOTE} status"]  # the second call stayed on S3


# ------------------------------------------------------------------ wake


def _wake_with(monkeypatch, code, outcomes=2):
    from botocore.exceptions import ClientError

    from kiro_remote import remote as r

    err = ClientError({"Error": {"Code": code, "Message": "x"}}, "InvokeAgentRuntime")
    queue = [err] * outcomes + [{"response": types.SimpleNamespace(read=lambda: b"{}")}]

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    sleeps = []
    monkeypatch.setattr(r.time, "sleep", sleeps.append)
    monkeypatch.setattr(r.random, "random", lambda: 0.0)
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    remote.wake()
    return sleeps


def test_a_start_conflict_is_retried_after_half_a_second_then_doubling(monkeypatch):
    assert _wake_with(monkeypatch, "RetryableConflictException") == [0.5, 1.0]


def test_throttling_keeps_the_one_second_start(monkeypatch):
    assert _wake_with(monkeypatch, "ThrottlingException") == [1.0, 2.0]


# ------------------------------------------------------------------ early wake in exec


def test_exec_starts_the_wake_before_the_git_probe_is_joined(monkeypatch):
    order = []

    def clean(root, history, find):
        repo = find()
        order.append("probe joined")
        return None, repo

    context = types.SimpleNamespace(
        state=types.SimpleNamespace(session_is_fresh=lambda idle: False, session="old"),
        cfg=types.SimpleNamespace(idle_timeout=60))
    remote = types.SimpleNamespace(session_id="new")
    context.work_session = lambda *a, **k: (order.append("work_session"), remote)[1]
    monkeypatch.setattr(c, "_clean_commit", clean)
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": "o/r", "upstream": None, "remotes": []})
    monkeypatch.setattr(c, "_BackgroundWake", lambda r: order.append("wake") or "waker")
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda: __import__("pathlib").Path("."))

    class Stop(Exception):
        pass

    monkeypatch.setattr(c, "new_job_id", lambda: (_ for _ in ()).throw(Stop()))
    monkeypatch.setattr(c, "_stop_woken", lambda *a: None)
    with pytest.raises(Stop):
        c.cmd_exec(context, "true", False, False, [], False)
    assert order[:3] == ["work_session", "wake", "probe joined"]


_ = (RESULT, SessionRecord)
