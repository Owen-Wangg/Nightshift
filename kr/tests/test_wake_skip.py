"""Skipping the wake for a session known to be up, and sending the ready probe with the first script piece."""

from __future__ import annotations

import asyncio

import pytest
from test_remote_shell import FakeClient, ScriptedShell

from kiro_remote import remote as r
from kiro_remote.config import KrError


class Shell(ScriptedShell):
    """ScriptedShell that also runs the script when the probe and a script piece arrive in one send."""

    async def send(self, text):
        await super().send(text)
        if text.startswith("echo __KR_READ") and text.endswith("exit\n") and self.run_script:
            await super().send("exit\n")


def make(known_up, shells, fail_open=None):
    remote = r.Remote.__new__(r.Remote)
    remote._woken, remote._shells, remote._known_up = False, 0, known_up
    remote.runtime_arn, remote.session_id = "arn", "sess"
    remote.calls = []
    remote.wake_calls = 0

    def wake(deadline=None):
        remote.wake_calls += 1
        remote._woken = True

    remote.wake = wake

    def client():
        class C(FakeClient):
            def open_shell(self, **kw):
                remote.calls.append("open")
                return shells.pop(0)

        return C(None)

    remote._client = client
    return remote


class SlowOpen(Shell):
    async def __aenter__(self):
        await asyncio.sleep(1)
        return self


class FailOpen(Shell):
    async def __aenter__(self):
        raise ConnectionError("down")


def test_known_up_session_opens_without_waking():
    remote = make(True, [Shell("t")])
    flt = r.OutputFilter(None, "t")
    asyncio.run(remote._run_script(r.build_script("echo hi", "t"), flt, 10))
    assert remote.wake_calls == 0


def run_with_token(remote, monkeypatch):
    monkeypatch.setattr(r, "new_token", lambda: "t")
    return remote.run("echo hi")


def test_run_skips_wake_when_known_up(monkeypatch):
    remote = make(True, [Shell("t")])
    assert run_with_token(remote, monkeypatch) == (0, "hi\n")
    assert remote.wake_calls == 0


def test_run_wakes_when_not_known_up(monkeypatch):
    remote = make(False, [Shell("t")])
    run_with_token(remote, monkeypatch)
    assert remote.wake_calls == 1


@pytest.mark.parametrize("bad", [SlowOpen, FailOpen])
def test_failed_fast_open_wakes_and_retries(monkeypatch, bad):
    monkeypatch.setattr(r, "FAST_OPEN_TIMEOUT", 0.05)
    remote = make(True, [bad("t"), Shell("t")])
    assert run_with_token(remote, monkeypatch) == (0, "hi\n")
    assert remote.wake_calls == 1 and remote.calls == ["open", "open"]


def test_slow_open_without_hint_keeps_the_long_timeout(monkeypatch):
    monkeypatch.setattr(r, "FAST_OPEN_TIMEOUT", 0.05)

    class Slowish(Shell):
        async def __aenter__(self):
            await asyncio.sleep(0.2)
            return self

    remote = make(False, [Slowish("t")])
    assert run_with_token(remote, monkeypatch) == (0, "hi\n")


def test_first_shell_sends_probe_alone_later_shells_send_it_with_the_first_piece():
    script = r.build_script("echo hi", "t", b"x" * 20000)
    remote = make(True, [])
    first, second = ScriptedShell("t"), ScriptedShell("t")
    shells = [first, second]
    remote._client = lambda: FakeClient(shells.pop(0))
    for _ in range(2):
        asyncio.run(remote._run_script(script, r.OutputFilter(None, "t")))
    probe = r._ready_cmd("t") + "\n"
    assert first.sent[0] == probe and "".join(first.sent[1:]) == script
    pieces = r.split_script(script)
    assert second.sent[0] == probe + pieces[0] and "".join(second.sent) == probe + script


def test_silent_second_shell_still_times_out_in_the_ready_phase(monkeypatch):
    monkeypatch.setattr(r, "READY_TIMEOUT", 0.05)
    remote = make(True, [])
    remote._shells = 1
    remote._client = lambda: FakeClient(ScriptedShell("t", answer_probe=False))
    with pytest.raises(KrError, match="ready step"):
        asyncio.run(remote._run_script(r.build_script("echo hi", "t"), r.OutputFilter(None, "t")))


def _ctx(known_up):
    from kiro_remote import commands

    ctx = object.__new__(commands.Context)
    ctx.boto, ctx.cfg, ctx._known_up = object(), type("Cfg", (), {"runtime_arn": "arn"})(), known_up
    return ctx


def test_only_the_session_fresh_before_the_command_is_known_up(monkeypatch):
    from kiro_remote import commands

    seen = []
    monkeypatch.setattr(commands, "Remote", lambda boto, arn, sid, known_up=False: seen.append((sid, known_up)))
    _ctx("kr-old").remote("kr-old")
    _ctx("kr-old").remote("kr-new")  # a session this command created or claimed: wake as before
    _ctx(None).remote("kr-old")  # the current session had gone idle
    assert seen == [("kr-old", True), ("kr-new", False), ("kr-old", False)]


def test_a_new_session_is_not_known_up_after_touch(tmp_path, monkeypatch):
    from kiro_remote import commands
    from kiro_remote.config import State

    state = State()
    assert not state.session_is_fresh(3600)
    ctx = object.__new__(commands.Context)
    ctx.state, ctx.cfg = state, type("Cfg", (), {"idle_timeout": 3600, "runtime_arn": "arn"})()
    ctx._known_up = ctx.state.session if ctx.state.session_is_fresh(ctx.cfg.idle_timeout) else None
    state.touch_session("kr-brand-new")  # what work_session does before remote()
    assert state.session_is_fresh(3600) and ctx._known_up is None