"""kiro/warmup.py: the Chromium warm-up runs in its own session, kills the process group, uses a temp profile."""

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kiro/warmup.py runs in the Linux image")


def _load():
    spec = importlib.util.spec_from_file_location("ns_warmup_chromium", KIRO / "warmup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeProc:
    pid = 424242

    def __init__(self, timeout=False):
        self.timeout, self.killed = timeout, False

    def wait(self, timeout=None):
        if self.timeout and not self.killed:
            raise subprocess.TimeoutExpired("chromium", timeout)
        return 0

    def kill(self):
        self.killed = True


@linux_only
@pytest.mark.parametrize("timeout", [False, True])
def test_group_is_killed_after_the_run_and_profile_is_a_temp_dir(monkeypatch, timeout):
    wu = _load()
    seen = {}

    def popen(args, **kw):
        seen["args"], seen["kw"] = args, kw
        seen["profile"] = next(a.split("=", 1)[1] for a in args if a.startswith("--user-data-dir="))
        assert os.path.isdir(seen["profile"])
        return FakeProc(timeout)

    monkeypatch.setattr(wu.subprocess, "Popen", popen)
    monkeypatch.setattr(wu.os, "killpg", lambda pid, sig: seen.setdefault("killpg", (pid, sig)))
    assert wu.run_chromium("/x/chrome") is (not timeout)
    assert seen["kw"]["start_new_session"] is True
    assert "--no-first-run" in seen["args"] and "--headless" in seen["args"] and seen["args"][-1] == "about:blank"
    assert seen["killpg"] == (FakeProc.pid, wu.signal.SIGKILL)
    assert not os.path.exists(seen["profile"])
    assert os.path.commonpath([seen["profile"], wu.tempfile.gettempdir()]) == wu.tempfile.gettempdir()


@linux_only
def test_warm_chromium_uses_run_chromium_not_the_default_profile(monkeypatch, tmp_path):
    wu = _load()
    binary = tmp_path / "chrome"
    binary.write_text("", encoding="utf-8")
    monkeypatch.setattr(wu, "find_chromium", lambda: str(binary))
    monkeypatch.setattr(wu, "run_chromium", lambda path: path == str(binary))
    assert wu.warm_chromium() is True


@linux_only
def test_helper_child_of_the_browser_does_not_survive(monkeypatch, tmp_path):
    """A fake browser starts a background helper and exits: the helper must be dead after the warm-up run."""
    wu = _load()
    pid_file = tmp_path / "helper.pid"
    script = tmp_path / "chrome"
    script.write_text(f'#!/bin/sh\nsleep 300 &\necho $! > "{pid_file}"\nexit 0\n', encoding="utf-8")
    script.chmod(0o755)
    assert wu.run_chromium(str(script)) is True
    pid = int(pid_file.read_text(encoding="utf-8"))
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"helper {pid} is still running")
