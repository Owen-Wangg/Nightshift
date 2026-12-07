"""Error paths and exit codes: no traceback reaches the user, stdout stays clean."""

import json
import sys

import pytest
import test_commands as tc
from botocore.exceptions import ParamValidationError
from test_commands import use_remote

from kiro_remote import cli, commands, config
from kiro_remote.config import State

ctx = tc.ctx  # fixture shared with test_commands.py


def test_unexpected_error_footer_survives_unreadable_config(monkeypatch, capsys):
    """The handler looks up the saved profile; an unreadable config dir must not turn that into a traceback."""
    monkeypatch.delenv("KR_DEBUG", raising=False)

    def boom(args):
        raise RuntimeError("kaboom")

    def denied(cls):
        raise PermissionError(13, "Permission denied", "config.json")

    monkeypatch.setattr(cli, "_dispatch", boom)
    monkeypatch.setattr(config.Config, "load", classmethod(denied))
    rc = cli.main(["whoami"])
    out = capsys.readouterr()
    assert rc == 2
    assert "kaboom" in out.err and "Traceback" not in out.err
    assert out.out == ""


@pytest.mark.parametrize("argv", [["status", "--json", "--bogus"], ["fan", "p", "--max-jobs", "0"],
                                  ["office", "--port", "99999"]])
def test_argparse_errors_exit_2_with_empty_stdout(capsys, argv):
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)
    assert raised.value.code == 2
    out = capsys.readouterr()
    assert out.out == "" and "error" in out.err


def test_kr_error_with_json_leaves_stdout_empty(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    assert cli.main(["status", "--json"]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "kr onboard" in out.err
    assert sys.platform  # keep the import used on every platform


def test_json_error_paths_never_print_non_json(monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("late failure")

    monkeypatch.setattr("kiro_remote.commands.Context", boom)
    monkeypatch.delenv("KR_DEBUG", raising=False)
    assert cli.main(["sessions", "--json"]) == 2
    out = capsys.readouterr()
    assert out.out == "" or json.loads(out.out) is not None


def test_stop_does_not_claim_removal_when_state_cannot_be_saved(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-short")
    ctx.state.save()
    remote = use_remote(ctx, monkeypatch, tc.FakeRemote("sess-short"))
    remote.stop = lambda: (_ for _ in ()).throw(ParamValidationError(report="Invalid length"))

    def locked():
        raise config.KrError("kr can't read its state file right now")

    monkeypatch.setattr(ctx.state, "save", locked)
    assert commands.cmd_stop(ctx, None) == 0
    err = capsys.readouterr().err
    assert "Removed it from local state" not in err and "Couldn't update the local state" in err
    assert State.load().session == "sess-short"


def test_stop_succeeds_even_if_the_local_state_cannot_be_saved(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-aaaaaa111111aaaaaa111111aaaaaa111111")
    ctx.state.save()
    use_remote(ctx, monkeypatch, tc.FakeRemote("sess-aaaaaa111111aaaaaa111111aaaaaa111111"))

    def locked():
        raise config.KrError("kr can't read its state file right now")

    monkeypatch.setattr(ctx.state, "save", locked)
    assert commands.cmd_stop(ctx, None) == 0
    assert "Couldn't update the local state" in capsys.readouterr().err
