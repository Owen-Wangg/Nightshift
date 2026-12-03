"""Regression tests for argument edge cases in commands.py (exit codes, empty fetch paths, empty session)."""

from __future__ import annotations

import pytest
import test_commands as tc
from test_commands import FakeRemote, add_job, use_remote

from kiro_remote import commands as c
from kiro_remote.config import KrError

ctx = tc.ctx
exec_setup = tc.exec_setup


def test_exit_status_never_wraps_to_success():
    assert c.exit_status("256") == 1
    assert c.exit_status("512") == 1
    assert c.exit_status("255") == 255
    assert c.exit_status("-9") == 137


def test_fetch_refuses_an_empty_path(ctx, monkeypatch):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    for paths in ([""], ["dist", "  "]):
        with pytest.raises(KrError, match="empty"):
            c.cmd_fetch(ctx, paths, None, ".")
    assert remote.commands == []


def test_exec_background_fetch_hint_quotes_paths_with_spaces(ctx, exec_setup, capsys):
    assert c.cmd_exec(ctx, "make", True, False, ["my out/a.txt"], False) == 0
    assert "kr fetch 'my out/a.txt' --job" in capsys.readouterr().err


def test_stop_refuses_an_empty_session_id(ctx, monkeypatch):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    ctx.state.session = "sess-current-0123456789"
    with pytest.raises(KrError, match="session ID is empty"):
        c.cmd_stop(ctx, " ")
    assert not remote.stopped
