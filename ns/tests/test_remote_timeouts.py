"""ns-remote: NS_JOB_TIMEOUT parsing at import and the time limit on git during job preparation."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
import types

import pytest
from test_runtime import SCRIPT

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="ns-remote runs only on the Linux microVM (fcntl)")


def _load(monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    loader = importlib.machinery.SourceFileLoader("ns_remote_timeouts", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", ["abc", "0", "-5", ""])
def test_bad_job_timeout_does_not_break_import(monkeypatch, value):
    monkeypatch.setenv("NS_JOB_TIMEOUT", value)
    module = _load(monkeypatch)
    assert module.JOB_TIMEOUT_SECONDS == 8 * 3600
    module.apply_job_timeout()
    assert module.JOB_TIMEOUT_SECONDS == 8 * 3600


def test_job_timeout_is_applied(monkeypatch):
    module = _load(monkeypatch)
    monkeypatch.setenv("NS_JOB_TIMEOUT", "120")
    module.apply_job_timeout()
    assert module.JOB_TIMEOUT_SECONDS == 120


def test_hung_git_becomes_job_error(monkeypatch):
    module = _load(monkeypatch)

    def hang(cmd, **kwargs):
        assert kwargs.get("timeout") == module.GIT_PREP_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(module.subprocess, "run", hang)
    with pytest.raises(module.JobError, match="timed out"):
        module.git("fetch", "origin")
    assert module.git("fetch", "origin", check=False).returncode == 124
