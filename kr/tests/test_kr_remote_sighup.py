"""kr-remote: helpers that signal groups or sessions never reach processes outside the job (SIGHUP, exit 129)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
import types

import pytest
from test_runtime import SCRIPT

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on the Linux microVM")


def _load(monkeypatch, name):
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    loader = importlib.machinery.SourceFileLoader(name, str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class _Proc:
    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))
    monkeypatch.setattr(os, "killpg", lambda pid, sig: calls.append(("killpg", pid, sig)))
    return calls


@linux_only
@pytest.mark.parametrize("pid", [-1, 0, 1])
def test_kill_process_group_refuses_low_pgid(monkeypatch, sent, pid):
    module = _load(monkeypatch, "kr_remote_sighup_a")
    module.kill_process_group(_Proc(pid), grace=0)
    assert sent == []


@linux_only
def test_kill_process_group_refuses_own_group_and_session(monkeypatch, sent):
    module = _load(monkeypatch, "kr_remote_sighup_b")
    for pid in {os.getpid(), os.getpgrp(), os.getsid(0)}:
        module.kill_process_group(_Proc(pid), grace=0)
    assert sent == []


@linux_only
@pytest.mark.parametrize("leader", [-1, 0, 1])
def test_sweep_refuses_low_leader(monkeypatch, sent, leader):
    module = _load(monkeypatch, "kr_remote_sighup_c")
    assert module.sweep_job_processes("sighup-job-low", leader, grace=0) == 0
    assert sent == []


@linux_only
def test_sweep_refuses_own_session_and_group(monkeypatch, sent):
    module = _load(monkeypatch, "kr_remote_sighup_d")
    for leader in {os.getpid(), os.getpgrp(), os.getsid(0)}:
        assert module.sweep_job_processes("sighup-job-own", leader, grace=0) == 0
    assert sent == []


@linux_only
def test_sweep_never_signals_our_group_even_with_marker(monkeypatch, sent):
    # Our own environment holds the marker and our session is not the leader's: still nothing is sent to
    # our pid, our group or our session.
    module = _load(monkeypatch, "kr_remote_sighup_e")
    monkeypatch.setenv("KR_JOB_ID", "sighup-job-marker")
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    module.sweep_job_processes("sighup-job-marker", 2**22 + 7, grace=0)
    assert all(call[1] not in (os.getpid(), os.getpgrp(), os.getsid(0)) for call in sent)


@linux_only
def test_kill_new_sessions_skips_nothing_foreign(monkeypatch, sent):
    module = _load(monkeypatch, "kr_remote_sighup_f")
    module._kill_new_sessions_of_ours()
    assert all(call[1] >= 2 and call[1] not in (os.getpgrp(), os.getsid(0)) for call in sent)
