"""Messages a new user meets with an expired AWS login: say what to run, not a botocore internal."""

from __future__ import annotations

import types

import pytest
from botocore.exceptions import SSOTokenLoadError

from kiro_remote import commands as c
from kiro_remote.config import State

SESSION = "kr-me-" + "a" * 32


def _ctx():
    state = State()
    state.session = SESSION
    ctx = types.SimpleNamespace(cfg=types.SimpleNamespace(profile="dev", developer="me", bucket="b"), state=state)
    ctx.record = lambda *a, **k: None
    return ctx


class _Expired:
    session_id = SESSION

    def stop(self):
        raise SSOTokenLoadError(error_msg="Token for s does not exist")

    def run_json(self, *a, **k):
        raise SSOTokenLoadError(error_msg="Token for s does not exist")


def test_stop_with_expired_login_names_the_fix(capsys):
    ctx = _ctx()
    ctx.remote = lambda target: _Expired()
    ctx.state.save = lambda: None
    assert c.cmd_stop(ctx, None) == 1
    err = capsys.readouterr().err
    assert "aws sso login --profile dev" in err
    assert "Error loading SSO Token" not in err


def test_failed_start_with_expired_login_names_the_fix(monkeypatch):
    ctx = _ctx()
    monkeypatch.setattr(c, "_job_states", lambda *a, **k: {"j": "unknown"})
    with pytest.raises(c.KrError) as caught:
        c._start_recorded(ctx, _Expired(), "j", "run", None, "s", {})
    assert "aws sso login --profile dev" in str(caught.value)
    assert "Error loading SSO Token" not in str(caught.value)


def test_command_typo_suggests_the_command(capsys):
    from kiro_remote import cli

    with pytest.raises(SystemExit) as caught:
        cli.main(["runn", "hi"])
    assert caught.value.code == 2
    assert "Did you mean 'run'?" in capsys.readouterr().err


def test_unrelated_word_gets_no_suggestion(capsys):
    from kiro_remote import cli

    with pytest.raises(SystemExit) as caught:
        cli.main(["zzzzzz"])
    assert caught.value.code == 2
    assert "Did you mean" not in capsys.readouterr().err
