"""User-facing message fixes: EOF hint and stdout cleanliness of filtered kr status."""

from __future__ import annotations

from kiro_remote import cli, extras
from kiro_remote import commands as c


def test_eof_hint_only_mentions_yes_for_offboard(monkeypatch, capsys):
    def boom(args):
        raise EOFError

    monkeypatch.setattr(cli, "_dispatch", boom)
    assert cli.main(["keys"]) == 2
    err = capsys.readouterr().err
    assert "--yes" not in err and "terminal" in err
    assert cli.main(["offboard"]) == 2
    assert "--yes" in capsys.readouterr().err


def test_filtered_status_with_no_jobs_prints_nothing_on_stdout(monkeypatch, capsys):
    monkeypatch.setattr(c, "cmd_status", lambda ctx, select=None, as_json=False, none_note=None: c.say(none_note) or 0)
    assert extras.cmd_status(None, running=True) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert "No running jobs" in out.err
