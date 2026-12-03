"""--json keeps stdout pure JSON on every platform: progress notes must go to stderr."""

import json
import sys
from unittest.mock import patch

import pytest

from kiro_remote import cli


def _fake(*args, **kwargs):
    from kiro_remote.output import say

    say("Current session ...abcdef is probably still running. End it with: kr stop")
    print(json.dumps([{"id": "j1"}]))
    return 0


@pytest.mark.parametrize("command,target", [("status", "kiro_remote.extras.cmd_status"),
                                            ("sessions", "kiro_remote.sessions.cmd_sessions")])
def test_json_sends_notes_to_stderr_even_on_windows(monkeypatch, capsys, command, target):
    monkeypatch.delenv("KR_PROGRESS", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")  # progress defaults to stdout there
    with patch(target, _fake), patch("kiro_remote.commands.Context"):
        assert cli._dispatch(cli._parser().parse_args([command, "--json"])) == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == [{"id": "j1"}]
    assert "probably still running" in out.err


def test_without_json_windows_progress_still_goes_to_stdout(monkeypatch, capsys):
    monkeypatch.delenv("KR_PROGRESS", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    with patch("kiro_remote.extras.cmd_status", _fake), patch("kiro_remote.commands.Context"):
        assert cli._dispatch(cli._parser().parse_args(["status"])) == 0
    assert "probably still running" in capsys.readouterr().out