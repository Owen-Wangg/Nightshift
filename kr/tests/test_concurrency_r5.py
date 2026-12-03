"""Concurrency regressions: client creation in threads, children killed during a spawn."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kiro_remote import remote as remote_mod

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")


class OverlapDetectingSession:
    """A boto3.Session stand-in that notes when two threads are inside client() together."""

    def __init__(self):
        self.inside = 0
        self.overlapped = False
        self._guard = threading.Lock()

    def client(self, *args, **kwargs):
        with self._guard:
            self.inside += 1
            self.overlapped = self.overlapped or self.inside > 1
        time.sleep(0.05)
        with self._guard:
            self.inside -= 1
        return object()


def test_http_clients_are_not_created_by_two_threads_at_once():
    """boto3 sessions are not thread safe; kr stop --all builds one client per thread from one session."""
    session = OverlapDetectingSession()
    remotes = [remote_mod.Remote(session, "arn", f"s{i}") for i in range(6)]
    threads = [threading.Thread(target=r._http_client) for r in remotes]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not session.overlapped


@linux_only
def test_child_that_has_not_reached_setsid_is_killed_too():
    """A termination inside Popen can land before the child's setsid: it is not a session leader yet."""
    loader = importlib.machinery.SourceFileLoader("kr_remote_r5", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_r5", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    child = subprocess.Popen(["sleep", "60"])  # same session as us, like a child caught before setsid
    try:
        mod._kill_new_sessions_of_ours()
        assert child.wait(timeout=5) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
