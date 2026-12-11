"""Overlap work: a shell opened early, the SDK imported early, and a parallel `kr-remote status`."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

from kiro_remote import cli
from kiro_remote import remote as r

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote is Linux VM code")


class FakeCM:
    def __init__(self):
        self.exited = 0

    async def __aexit__(self, *args):
        self.exited += 1


def make_remote(monkeypatch, *, known_up=True, open_errors=0, run_errors=0):
    remote = r.Remote(None, "arn", "sess-1", known_up=known_up)
    log = {"opens": 0, "cms": [], "runs": []}

    async def open_shell(self, timeout):
        log["opens"] += 1
        if log["opens"] <= open_errors:
            raise OSError("open failed")
        cm = FakeCM()
        log["cms"].append(cm)
        return cm, object(), object()

    async def run_script(self, script, flt, open_timeout=None, opened=None):
        if opened is not None:
            cm, _shell, _guard = await __import__("asyncio").wrap_future(opened)
            await cm.__aexit__()
        else:
            await open_shell(self, open_timeout)
        log["runs"].append(opened is not None)
        flt.rc = 0

    monkeypatch.setattr(r.Remote, "_open_shell", open_shell)
    monkeypatch.setattr(r.Remote, "_run_script", run_script)
    monkeypatch.setattr(r.Remote, "wake", lambda self, deadline=None: setattr(self, "_woken", True))
    return remote, log


def test_run_uses_the_preopened_shell(monkeypatch):
    remote, log = make_remote(monkeypatch)
    remote.preopen()
    rc, _ = remote.run("true")
    assert rc == 0
    assert log["opens"] == 1 and log["runs"] == [True]
    assert log["cms"][0].exited == 1  # closed once, by the run
    assert remote._pre is None
    remote.close_preopen()  # nothing left to close, and no error


def test_failed_early_open_falls_back_to_the_usual_path(monkeypatch):
    remote, log = make_remote(monkeypatch, open_errors=1)
    remote.preopen()
    rc, _ = remote.run("true")
    assert rc == 0
    assert log["opens"] == 2 and log["runs"] == [False]


def test_unused_preopened_shell_is_closed(monkeypatch):
    remote, log = make_remote(monkeypatch)
    remote.preopen()
    pre = remote._pre
    pre.opened.result(timeout=5)
    remote.close_preopen()
    assert log["cms"][0].exited == 1
    assert not pre.thread.is_alive()
    assert remote._pre is None


def test_close_while_still_opening_leaves_no_thread(monkeypatch):
    remote = r.Remote(None, "arn", "sess-1", known_up=True)
    gate = threading.Event()

    async def slow_open(self, timeout):
        import asyncio

        while not gate.is_set():
            await asyncio.sleep(0.01)

    monkeypatch.setattr(r.Remote, "_open_shell", slow_open)
    remote.preopen()
    pre = remote._pre
    remote.close_preopen()
    gate.set()
    assert not pre.thread.is_alive()


def test_no_preopen_for_a_session_that_may_be_cold(monkeypatch):
    remote, log = make_remote(monkeypatch, known_up=False)
    remote.preopen()
    assert remote._pre is None and log["opens"] == 0


def test_exec_closes_the_preopened_shell_on_error(monkeypatch):
    from kiro_remote import commands as c

    events = []

    class FakeRemote:
        session_id = "s1"

        def preopen(self):
            events.append("preopen")

        def close_preopen(self):
            events.append("close")

    class FakeState:
        session = "s1"

        def session_is_fresh(self, _):
            return True

    class FakeCtx:
        state = FakeState()
        cfg = type("Cfg", (), {"idle_timeout": 60})()

        def work_session(self, *a, **k):
            return FakeRemote()

    monkeypatch.setattr(c, "repo_root", lambda: Path("."))
    monkeypatch.setattr(c, "_clean_commit", lambda *a, **k: (None, {"slug": "o/r"}))
    monkeypatch.setattr(c, "_subdir", lambda root: "")
    monkeypatch.setattr(c, "_release_hold", lambda sid: None)

    def boom(*a, **k):
        raise c.KrError("snapshot failed")

    monkeypatch.setattr(c, "_import_changes", boom)
    with pytest.raises(c.KrError, match="snapshot failed"):
        c.cmd_exec(FakeCtx(), "ls", False, False, [], False)
    assert events == ["preopen", "close"]


@pytest.mark.parametrize("command,starts", [("exec", True), ("status", True), ("resume", True), ("doctor", False),
                                            ("onboard", False), (None, False)])
def test_sdk_preload_only_for_session_commands(monkeypatch, command, starts):
    from kiro_remote import aws

    called = threading.Event()
    monkeypatch.setattr(aws, "load_sdk", lambda runtime=False: called.set() if runtime else None)
    monkeypatch.delenv("KR_NO_PRELOAD", raising=False)
    cli._preload_sdk(command)
    assert called.wait(2 if starts else 0.2) is starts


def test_sdk_preload_swallows_errors(monkeypatch):
    from kiro_remote import aws

    done = threading.Event()

    def bad(runtime=False):
        done.set()
        raise ImportError("nope")

    monkeypatch.setattr(aws, "load_sdk", bad)
    monkeypatch.delenv("KR_NO_PRELOAD", raising=False)
    cli._preload_sdk("exec")
    assert done.wait(2)


@pytest.fixture()
def rem():
    loader = importlib.machinery.SourceFileLoader("kr_remote_overlap", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_overlap", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@linux_only
def test_status_parallel_read_keeps_order_limit_and_skips(rem, tmp_path, monkeypatch, capsys):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    ids = [f"j20260101-0000{i:02d}-aaaaaa" for i in range(12)]
    for i, job_id in enumerate(ids):
        d = jobs / job_id
        d.mkdir()
        if i % 4 == 1:
            continue  # no spec.json: skipped, and the next folder takes its place
        (d / "spec.json").write_text(json.dumps({"mode": "exec", "command": f"c{i}", "repo": {"slug": "o/r"}}))
        (d / "started_at").write_text(f"2026-01-01T00:00:{i:02d}")
        (d / "exit_code").write_text("0")
    monkeypatch.setattr(rem, "JOBS_DIR", jobs)
    assert rem.cmd_status(limit=5) == 0
    out = json.loads(capsys.readouterr().out)
    assert [j["id"] for j in out] == [ids[i] for i in (11, 10, 8, 7, 6)]
    assert out[0] == {"id": ids[11], "mode": "exec", "repo": "o/r", "summary": "c11",
                      "started_at": "2026-01-01T00:00:11", "state": "finished:0", "workdir_here": False}


def test_a_preopened_run_still_stops_on_ctrl_c():
    """A plain Future.result() wait ignores Ctrl+C on Windows; the pre-opened run must not hang until the job ends."""
    import _thread
    import asyncio
    import threading
    import time

    from kiro_remote import remote as r

    pre = object.__new__(r._PreOpened)
    pre.loop = asyncio.new_event_loop()
    pre.thread = threading.Thread(target=pre.loop.run_forever, daemon=True)
    pre.thread.start()
    cancelled = threading.Event()

    async def forever():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    threading.Timer(0.3, _thread.interrupt_main).start()
    begin = time.monotonic()
    try:
        pre.run(forever())
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("Ctrl+C was not seen")
    finally:
        pre.loop.call_soon_threadsafe(pre.loop.stop)
        pre.thread.join(5)
        pre.loop.close()
    assert time.monotonic() - begin < 3
    assert cancelled.wait(2)