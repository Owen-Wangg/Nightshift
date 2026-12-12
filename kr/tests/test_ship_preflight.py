"""kr ship pre-flight: checks run concurrently, the session wakes meanwhile, a failure stops a woken session."""

from __future__ import annotations

import stat
import sys
import threading

import pytest

from kiro_remote import ship
from kiro_remote.config import KrError

DET = {"fork": "me/r", "upstream": "o/r", "fork_remote": "origin", "upstream_remote": "upstream"}


def patch(monkeypatch, **fns):
    defaults = {"detect": lambda root, up: dict(DET), "check_clean": lambda root: None,
                "check_main": lambda root, det: None, "check_base": lambda root, det: None}
    defaults.update(fns)
    for name, fn in defaults.items():
        monkeypatch.setattr(ship, name, fn)


def boom(text):
    def fn(*a):
        raise KrError(text)
    return fn


def test_detect_and_clean_run_together_then_main_and_base(monkeypatch):
    first, second = threading.Barrier(2, timeout=10), threading.Barrier(2, timeout=10)
    seen = []

    def at(barrier, name):
        barrier.wait()  # times out unless both checks are in flight together
        seen.append(name)

    patch(monkeypatch,
          detect=lambda root, up: at(first, "detect") or dict(DET),
          check_clean=lambda root: at(first, "clean"),
          check_main=lambda root, det: at(second, "main"),
          check_base=lambda root, det: at(second, "base"))
    assert ship.preflight("/r", None)["fork"] == "me/r"
    assert sorted(seen) == ["base", "clean", "detect", "main"]


def test_first_error_in_sequential_order_wins(monkeypatch):
    patch(monkeypatch, check_main=boom("main"), check_base=boom("base"))
    with pytest.raises(KrError, match="main"):
        ship.preflight("/r", None)
    patch(monkeypatch, detect=boom("detect"), check_clean=boom("clean"))
    with pytest.raises(KrError, match="detect"):
        ship.preflight("/r", None)
    patch(monkeypatch, check_clean=boom("clean"))
    with pytest.raises(KrError, match="clean"):
        ship.preflight("/r", None)


def test_wake_runs_and_success_does_not_stop(monkeypatch):
    patch(monkeypatch)
    events = []
    ship.preflight("/r", None, lambda: events.append("wake"), lambda: events.append("stop"))
    assert events == ["wake"]


def test_failure_stops_the_session_after_wake_finished(monkeypatch):
    events = []
    patch(monkeypatch, check_base=boom("nope"))
    with pytest.raises(KrError, match="nope"):
        ship.preflight("/r", None, lambda: events.append("wake"), lambda: events.append("stop"))
    assert events == ["wake", "stop"]


class FakeRemote:
    def __init__(self, sid):
        self.session_id, self.woken, self.stopped = sid, 0, 0

    def wake(self):
        self.woken += 1

    def stop(self):
        self.stopped += 1


class Ctx:
    def __init__(self, current, new):
        self.state = type("S", (), {"session": current})()
        self.remote = FakeRemote(new)

    def work_session(self, new, mode):
        return self.remote


def setup(monkeypatch, **fns):
    patch(monkeypatch, **fns)
    monkeypatch.setattr(ship, "repo_root", lambda: "/r")
    order = []
    monkeypatch.setattr(ship.mg, "cmd_merge", lambda *a, **k: order.append(("merge", k.get("remote"))) or 9)
    return order


def test_merge_starts_after_checks_with_the_woken_session(monkeypatch):
    ctx = Ctx("s1", "s1")
    order = setup(monkeypatch)
    ship.cmd_ship(ctx, ["agent/*"], "integration/x", "t", None, None)
    assert order == [("merge", ctx.remote)] and ctx.remote.woken == 1 and ctx.remote.stopped == 0


def test_failed_check_stops_a_session_created_for_this_ship(monkeypatch):
    ctx = Ctx("s1", "s2")
    order = setup(monkeypatch, check_base=boom("bad base"))
    with pytest.raises(KrError, match="bad base"):
        ship.cmd_ship(ctx, ["agent/*"], "integration/x", "t", None, None)
    assert ctx.remote.stopped == 1 and order == []


def test_failed_check_keeps_a_shared_session(monkeypatch):
    ctx = Ctx("s1", "s1")
    setup(monkeypatch, check_base=boom("bad base"))
    with pytest.raises(KrError):
        ship.cmd_ship(ctx, ["agent/*"], "integration/x", "t", None, None)
    assert ctx.remote.stopped == 0


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell hook")
def test_merge_remote_push_rejected_by_remote_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    from test_merge import Fork

    fork = Fork(tmp_path)
    fork.branch("agent/a", {"a.txt": b"a\n"})
    hook = fork.bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
    code, _out, result = fork.run("agent/a")
    assert code != 0 and "agent/integration-t" not in fork.heads()
    assert not (result or {}).get("pushed")
