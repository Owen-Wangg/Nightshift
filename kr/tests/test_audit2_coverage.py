"""Coverage holes from the audit: main() error handling, state caps, session_ended."""

from __future__ import annotations

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from kiro_remote import cli
from kiro_remote.config import (
    MAX_JOBS,
    MAX_SESSIONS,
    MAX_STOPPED,
    SESSION_MAX_SECONDS,
    JobRecord,
    KrError,
    SessionRecord,
    State,
)
from kiro_remote.sessions import session_ended


@pytest.fixture(autouse=True)
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    return tmp_path


def raising(error):
    def dispatch(args):
        raise error

    return dispatch


def test_main_keyboard_interrupt_exits_130(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_dispatch", raising(KeyboardInterrupt()))
    assert cli.main(["sessions"]) == 130
    assert "Interrupted." in capsys.readouterr().err


def test_main_kr_error_exits_2(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_dispatch", raising(KrError("boom")))
    assert cli.main(["sessions"]) == 2
    assert "kr: boom" in capsys.readouterr().err


def test_main_reports_unknown_exceptions_in_one_line(monkeypatch, capsys):
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli, "_dispatch", raising(RuntimeError("bug")))
    assert cli.main(["sessions"]) == 2
    assert "unexpected error: RuntimeError: bug" in capsys.readouterr().err


def test_main_reraises_unknown_exceptions_with_kr_debug(monkeypatch):
    monkeypatch.setenv("KR_DEBUG", "1")
    monkeypatch.setattr(cli, "_dispatch", raising(RuntimeError("bug")))
    with pytest.raises(RuntimeError):
        cli.main(["sessions"])


def test_main_aws_client_error_is_one_line_unless_debug(monkeypatch, capsys):
    error = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetObject")
    monkeypatch.setattr(cli, "_dispatch", raising(error))
    assert cli.main(["sessions"]) == 2
    assert "kr: AccessDenied:" in capsys.readouterr().err
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(ClientError):
        cli.main(["sessions"])


def test_main_botocore_error_is_one_line_unless_debug(monkeypatch, capsys):
    class Odd(BotoCoreError):
        fmt = "odd failure"

    monkeypatch.setattr(cli, "_dispatch", raising(Odd()))
    assert cli.main(["sessions"]) == 2
    assert "kr: AWS error: odd failure" in capsys.readouterr().err
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(Odd):
        cli.main(["sessions"])


def test_main_rejects_extra_arguments(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["sessions", "extra"])
    assert stop.value.code == 2
    assert "unrecognized arguments: extra" in capsys.readouterr().err


def test_main_resume_with_option_among_extras_is_rejected(capsys):
    with pytest.raises(SystemExit):
        cli.main(["resume", "job", "prompt", "--bogus"])
    assert "unrecognized arguments" in capsys.readouterr().err


def job(n):
    return JobRecord(f"j{n:04d}", "s", "run", None, "x", float(n))


def test_state_caps_keep_the_newest():
    state = State(jobs=[job(n) for n in range(MAX_JOBS + 1)],
                  sessions=[SessionRecord(f"s{n:04d}", float(n + 1), float(n + 1)) for n in range(MAX_SESSIONS + 1)],
                  stopped=[f"x{n:04d}" for n in range(MAX_STOPPED + 1)])
    state.save()
    loaded = State.load()
    assert len(loaded.jobs) == MAX_JOBS and loaded.jobs[0].id == "j0001"
    assert len(loaded.sessions) == MAX_SESSIONS and loaded.sessions[0].id == "s0001"
    assert len(loaded.stopped) == MAX_STOPPED and loaded.stopped[0] == "x0001"


def test_unreadable_state_save_writes_only_new_jobs(cfg_dir, monkeypatch):
    (cfg_dir / "state.json").write_text("{not json", encoding="utf-8")
    State(jobs=[job(1)]).save()
    assert [j.id for j in State.load().jobs] == ["j0001"]


def test_session_ended_cases():
    now = 1_000_000.0
    idle = 3600

    def state(**kw):
        return State(**kw)

    assert session_ended(state(stopped=["s"]), "s", idle, now)
    fresh = state(session="s", session_used=now, sessions=[SessionRecord("s", now - 100, now)])
    assert not session_ended(fresh, "s", idle, now)
    assert not session_ended(state(), "unknown", idle, now)  # no evidence
    old = [SessionRecord("o", now - SESSION_MAX_SECONDS + 1, now - 7200)]
    assert not session_ended(state(sessions=old), "o", idle, now)
    old = [SessionRecord("o", now - SESSION_MAX_SECONDS, now - 7200)]
    assert session_ended(state(sessions=old), "o", idle, now)
