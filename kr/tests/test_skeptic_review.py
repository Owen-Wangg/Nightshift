"""Regression tests from the skeptical review of PR #42."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kiro_remote import sessions
from kiro_remote.config import SessionRecord, State
from kiro_remote.remote import Remote

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote is Linux-only VM code")
def test_kr_remote_patterns_reject_a_trailing_newline():
    loader = importlib.machinery.SourceFileLoader("kr_remote_skeptic", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_skeptic", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    good = {
        "JOB_ID_PATTERN": "j20260101-000000-abc",
        "SLUG_PATTERN": "owner/name",
        "GITHUB_HTTPS_URL": "https://github.com/owner/name",
        "BUNDLE_REF_PATTERN": "refs/kr/exec",
    }
    for name, value in good.items():
        pattern = getattr(mod, name)
        assert pattern.match(value), name
        assert not pattern.match(value + "\n"), name
    with pytest.raises(mod.JobError):
        mod.check_job_id("j1\n")


def test_stop_all_creates_boto_clients_one_at_a_time(monkeypatch):
    """boto3.Session is not thread safe; the real Remote must not build clients from threads at once."""
    counters = {"inside": 0, "worst": 0}
    guard = threading.Lock()

    class FakeBoto:
        def client(self, *args, **kwargs):
            with guard:
                counters["inside"] += 1
                counters["worst"] = max(counters["worst"], counters["inside"])
            time.sleep(0.05)
            with guard:
                counters["inside"] -= 1
            return SimpleNamespace(stop_runtime_session=lambda **kw: {})

    state = State()
    state.sessions = [SessionRecord(id=f"sess-{i}" + "x" * 30, mode="run", started=1, last_used=1) for i in range(6)]
    boto = FakeBoto()
    ctx = SimpleNamespace(cfg=SimpleNamespace(idle_timeout=3600),
                          remote=lambda session_id: Remote(boto, "arn:runtime", session_id))
    monkeypatch.setattr(State, "load", classmethod(lambda cls: state))
    monkeypatch.setattr(State, "save", lambda self: None)
    assert sessions.stop_all(ctx) == 0
    assert counters["worst"] == 1
