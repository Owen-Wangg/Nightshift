"""CLI routing and main() error handling, with autospec'd handlers so signature drift fails."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from nightshift import cli, doctor, flow, sessions
from nightshift import commands as c
from nightshift import provisioning as p
from nightshift.config import KrError

# (argv, module, handler name, expected call args)
ROUTES = [
    (["onboard"], p, "cmd_onboard",
     (None, None, "kr", None, 8192, 3600, True, False, "none", None, None, None, False)),
    (["onboard", "--profile", "w", "--region", "r", "--prefix", "x", "--name", "n", "--memory", "2048",
      "--idle-timeout", "900", "--aws-access", "view", "--monthly-budget", "5", "--budget-email", "a@b.ca",
      "--no-smoke-test", "--takeover"], p, "cmd_onboard",
     ("w", "r", "x", "n", 2048, 900, False, True, "view", 5.0, "a@b.ca", None, False)),
    (["keys", "--profile", "w"], p, "cmd_keys", ("w", None)),
    (["upgrade"], p, "cmd_upgrade", (None, None, None, None, None, None, True, None)),
    (["upgrade", "--aws-access", "view", "--monthly-budget", "0", "--budget-email", "a@b.ca", "--image",
      "build-7", "--no-wait"], p, "cmd_upgrade", (None, None, "view", 0.0, "a@b.ca", "build-7", False, None)),
    (["offboard"], p, "cmd_offboard", (None, None, False, False)),
    (["offboard", "--delete-files", "--yes"], p, "cmd_offboard", (None, None, True, True)),
    (["admin", "deploy-base", "--prefix", "z"], p, "admin_deploy_base", (None, None, "z")),
    (["admin", "build-image", "--source", "s", "--allow-dirty"], p, "admin_build_image",
     (None, None, "kr", "s", True, None)),
    (["doctor", "--quick"], doctor, "run_doctor", (True, None, None)),
    (["doctor"], doctor, "run_doctor", (False, None, None)),
    (["flow", "m.yaml", "--repo", "o/r", "--max-jobs", "3", "--dry-run"], flow, "cmd_flow",
     (None, None, "m.yaml", "o/r", 3, True)),
]

# (argv, handler name, expected args after ctx, expected keyword arguments)
CTX_ROUTES = [
    (["status"], "cmd_status", (), {}),
    (["sessions"], "cmd_sessions", (), {}),
    (["logs"], "cmd_logs", (None, True), {}),
    (["logs", "ab12", "--no-follow"], "cmd_logs", ("ab12", False), {}),
    (["exec", "npm test", "--fetch", "a", "--fetch", "b", "--full", "--bg", "--new-session"], "cmd_exec",
     ("npm test", True, True, ["a", "b"], True), {}),
    (["fetch", "x", "y", "--job", "j", "--to", "out"], "cmd_fetch", (["x", "y"], "j", "out"), {}),
    (["attach", "--job", "j", "--new-session"], "cmd_attach", ("j", True), {}),
    (["stop", "--session", "s1"], "cmd_stop", ("s1", False), {}),
    (["stop", "--all"], "cmd_stop", (None, True), {}),
    (["sh", "ls"], "cmd_sh", ("ls",), {}),
    (["office", "--port", "80", "--no-browser"], "cmd_office", (80, False, 30), {}),
    (["run", "do it"], "cmd_run", ("do it", None, None, None, False, False, False), {}),
    (["run", "do it", "--repo", "o/r", "--base", "b", "--model", "m", "--bg", "--new-session",
      "--protect-tests", "--role", "qa"], "cmd_run", ("do it", "o/r", "b", "m", True, True, True), {"role": "qa"}),
    (["fan", "f.txt"], "cmd_fan", ("f.txt", None, None, None, False, 8, False), {}),
    (["fan", "f.txt", "--max-jobs", "2", "--stop-when-done", "--timeout", "5", "--role", "dev"], "cmd_fan",
     ("f.txt", None, None, None, False, 2, False),
     {"role": "dev", "stop_when_done": True, "timeout_minutes": 5.0}),
    (["resume", "next"], "cmd_resume", (None, "next", None, False, False), {}),
    (["resume", "j1", "next", "--bg", "--model", "m"], "cmd_resume", ("j1", "next", "m", True, False), {}),
    (["resume", "j1", "--bg", "next"], "cmd_resume", ("j1", "next", None, True, False), {}),
]


@pytest.mark.parametrize("argv,module,name,expected", ROUTES, ids=[f"{r[0][0]}{i}" for i, r in enumerate(ROUTES)])
def test_dispatch_routes_non_context_commands(argv, module, name, expected):
    with patch.object(module, name, autospec=True, return_value=7) as handler:
        assert cli.main(argv) == 7
    handler.assert_called_once_with(*expected)


@pytest.mark.parametrize("argv,name,expected,kwargs", CTX_ROUTES,
                         ids=[f"{r[0][0]}{i}" for i, r in enumerate(CTX_ROUTES)])
def test_dispatch_routes_context_commands(argv, name, expected, kwargs):
    module = sessions if name == "cmd_sessions" else c
    with patch.object(c, "Context", autospec=True) as context, \
            patch.object(module, name, autospec=True, return_value=9) as handler:
        assert cli.main(argv + ["--profile", "pp", "--region", "rr"]) == 9
    context.assert_called_once_with("pp", "rr")
    handler.assert_called_once_with(context.return_value, *expected, **kwargs)


def test_every_subcommand_has_a_route():
    parser = cli._parser()
    names = set(next(a for a in parser._actions if a.dest == "command").choices)
    routed = {r[0][0] for r in ROUTES} | {r[0][0] for r in CTX_ROUTES} | EXTRAS_ROUTED
    assert names == routed


EXTRAS_ROUTED = {"whoami", "cancel", "completion", "merge", "shard", "pool", "ship", "wait", "engine", "migrate", "eval"}  # eval: test_eval_core.py; engine: test_engine_client.py; merge: test_merge.py; shard: test_shard.py; pool: test_pool.py; ship: test_ship.py; wait: test_wait.py; migrate: test_config_migrate.py


def test_extras_commands_are_routed(capsys):
    from nightshift import extras
    with patch.object(c, "Context", autospec=True) as context:
        with patch.object(extras, "cmd_whoami", autospec=True, return_value=4) as whoami:
            assert cli.main(["whoami"]) == 4
        whoami.assert_called_once_with(context.return_value)
        with patch.object(extras, "cmd_cancel", autospec=True, return_value=5) as cancel:
            assert cli.main(["cancel", "ab12"]) == 5
        cancel.assert_called_once_with(context.return_value, "ab12")
    assert cli.main(["completion", "bash"]) == 0
    assert "kr" in capsys.readouterr().out


def test_resume_usage_errors(capsys):
    with patch.object(c, "Context", autospec=True):
        assert cli.main(["resume"]) == 2
        assert cli.main(["resume", "a", "b", "c"]) == 2
    assert "Usage: ns resume" in capsys.readouterr().err


def test_resume_prompt_after_double_dash_and_unknown_options(capsys):
    with patch.object(c, "Context", autospec=True) as context, \
            patch.object(c, "cmd_resume", autospec=True, return_value=0) as handler:
        assert cli.main(["resume", "j1", "--bg", "--", "- fix it"]) == 0
        handler.assert_called_once_with(context.return_value, "j1", "- fix it", None, True, False)
        with pytest.raises(SystemExit):
            cli.main(["resume", "j1", "--nope", "x"])
    assert "unrecognized arguments: --nope x" in capsys.readouterr().err


def test_unrecognized_arguments_for_other_commands():
    with pytest.raises(SystemExit):
        cli.main(["status", "extra"])


def raiser(error):
    def boom(args):
        raise error
    return boom


def test_krerror_exits_2_with_its_message(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_dispatch", raiser(KrError("bad")))
    assert cli.main(["status"]) == 2
    assert capsys.readouterr().err == "ns: bad\n"


def test_keyboard_interrupt_exits_130(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_dispatch", raiser(KeyboardInterrupt()))
    assert cli.main(["status"]) == 130
    assert "Interrupted." in capsys.readouterr().err


def test_eof_exits_2_with_a_hint(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_dispatch", raiser(EOFError()))
    assert cli.main(["offboard"]) == 2
    assert "--yes" in capsys.readouterr().err


def test_unexpected_error_is_reported_and_reraised_with_kr_debug(monkeypatch, capsys):
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli, "_dispatch", raiser(ValueError("oops")))
    assert cli.main(["status", "--profile", "x"]) == 2
    err = capsys.readouterr().err
    assert "unexpected error: ValueError: oops" in err and "KR_DEBUG=1" in err
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(ValueError):
        cli.main(["status", "--profile", "x"])


@pytest.mark.parametrize("error", [
    ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "op"),
    BotoCoreError(),
])
def test_aws_errors_are_one_line_unless_kr_debug(monkeypatch, capsys, error):
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli, "_dispatch", raiser(error))
    assert cli.main(["status", "--profile", "x"]) == 2
    assert capsys.readouterr().err.startswith("ns: ")
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(type(error)):
        cli.main(["status", "--profile", "x"])


def test_error_without_profile_still_reported_when_config_is_missing(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli, "_dispatch", raiser(RuntimeError("x")))
    assert cli.main(["status"]) == 2
    assert "unexpected error: RuntimeError" in capsys.readouterr().err
