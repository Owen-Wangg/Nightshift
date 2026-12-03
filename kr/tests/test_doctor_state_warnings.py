"""kr doctor: tracked session ids AWS would reject, and output when stdout is not a TTY."""
# ruff: noqa: F811
from __future__ import annotations

import io

from test_doctor import env, run  # noqa: F401

from kiro_remote.config import State


def _track(*ids):
    state = State()
    for session_id in ids:
        state.track_session(session_id)
    state.save()


def test_malformed_tracked_sessions_warn_with_stop_fix_and_do_not_fail(env, capsys):
    _track("kr-d-" + "a" * 32, "bad", "also bad")
    assert run() == 0
    out = capsys.readouterr().out
    assert "[warn] Tracked sessions AWS would reject: bad, also bad" in out
    assert "fix: kr stop --session bad" in out and "kr stop --session 'also bad'" in out
    assert "kr-d-" + "a" * 32 not in out
    assert "problem(s)" not in out


def test_no_warning_when_every_tracked_session_is_valid(env, capsys):
    _track("kr-d-" + "a" * 32)
    assert run() == 0
    assert "would reject" not in capsys.readouterr().out


def test_unreadable_state_file_adds_no_malformed_warning(env, tmp_path, capsys):
    (tmp_path / "state.json").write_text("{not json")
    assert run() == 0
    assert "would reject" not in capsys.readouterr().out


def test_output_is_plain_when_stdout_is_not_a_tty(env, monkeypatch):
    _track("bad")
    buffer = io.StringIO()
    monkeypatch.setattr("sys.stdout", buffer)
    assert not buffer.isatty()
    assert run() == 0
    out = buffer.getvalue()
    assert "\x1b" not in out and "\r" not in out
    assert out.count("[warn] Tracked sessions AWS would reject: bad") == 1
