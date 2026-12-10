"""kr main(): stream setup."""

from __future__ import annotations

import io
import sys

from kiro_remote import cli


def test_main_reconfigures_stdin_too(monkeypatch):
    seen = []

    class Stream(io.StringIO):
        def reconfigure(self, **kwargs):
            seen.append(kwargs["encoding"])

    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, Stream())
    monkeypatch.setattr(cli, "_dispatch", lambda args: 0)
    cli.main(["sessions"])
    assert seen == ["utf-8"] * 3


def _run(monkeypatch, argv, dispatch=None):
    if dispatch is not None:
        monkeypatch.setattr(cli, "_dispatch", dispatch)
    return cli.main(argv)


def test_office_port_out_of_range_is_a_usage_error(capsys):
    import pytest

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["office", "--port", "99999"])
    assert exit_info.value.code == 2
    assert "0-65535" in capsys.readouterr().err


def test_fan_timeout_rejects_nan_and_inf(capsys):
    import pytest

    for bad in ("nan", "inf"):
        with pytest.raises(SystemExit):
            cli.main(["fan", "p.txt", "--stop-when-done", "--timeout", bad])
    assert "finite" in capsys.readouterr().err


def test_resume_prompt_starting_with_dash_after_double_dash(monkeypatch):
    seen = {}
    _run(monkeypatch, ["resume", "J", "--bg", "--", "- fix it"], lambda args: seen.update(a=args.args) or 0)
    assert seen["a"] == ["J", "- fix it"]


def test_closed_stdin_prompt_exits_cleanly(monkeypatch, capsys):
    def boom(args):
        raise EOFError

    assert _run(monkeypatch, ["offboard"], boom) == 2
    assert "--yes" in capsys.readouterr().err


def test_broken_pipe_exits_quietly(monkeypatch):
    import os

    def boom(args):
        raise BrokenPipeError

    monkeypatch.setattr(os, "dup2", lambda *a: None)
    monkeypatch.setattr(os, "open", lambda *a: 0)
    assert _run(monkeypatch, ["sessions"], boom) == 0


def test_unexpected_error_is_one_line_unless_debug(monkeypatch, capsys):
    import pytest

    def boom(args):
        raise RuntimeError("weird")

    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: type("C", (), {"profile": None})()))
    assert _run(monkeypatch, ["sessions"], boom) == 2
    assert "unexpected error: RuntimeError: weird" in capsys.readouterr().err
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(RuntimeError):
        cli.main(["sessions"])


def test_aws_error_prints_code_once_with_hint(monkeypatch, capsys):
    from botocore.exceptions import ClientError

    err = ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "gone"}}, "InvokeAgentRuntime")

    def boom(args):
        raise err

    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: type("C", (), {"profile": None})()))
    assert _run(monkeypatch, ["sessions"], boom) == 2
    out = capsys.readouterr().err
    assert out.count("ResourceNotFoundException") == 1 and "kr doctor" in out


def test_max_usd_must_be_a_positive_number(capsys):
    import pytest

    for command in (["run", "x"], ["fan", "p.txt"], ["resume", "abcd", "x"]):
        for bad in ("0", "-1", "nan", "inf", "abc"):
            with pytest.raises(SystemExit):
                cli.main([*command, "--max-usd", bad])
    assert "above 0" in capsys.readouterr().err


def test_max_usd_reaches_run_resume_and_fan(monkeypatch):
    seen = {}
    from kiro_remote import commands as c

    class Ctx:
        state = type("S", (), {"jobs": []})()

    monkeypatch.setattr(c, "Context", lambda *a: Ctx())
    monkeypatch.setattr("kiro_remote.extras.warn_local_changes", lambda repo: None)
    for name in ("cmd_run", "cmd_fan", "cmd_resume"):
        monkeypatch.setattr(c, name, lambda *a, _n=name, **kw: seen.setdefault(_n, kw) and 0)
    cli.main(["run", "x", "--max-usd", "2.5"])
    cli.main(["fan", "p.txt", "--max-usd", "3"])
    cli.main(["resume", "abcd", "x", "--max-usd", "4"])
    assert [seen[n]["max_usd"] for n in ("cmd_run", "cmd_fan", "cmd_resume")] == [2.5, 3, 4]
    seen.clear()
    cli.main(["run", "x"])
    assert "max_usd" not in seen["cmd_run"]


def test_a_network_hint_printed_by_main_has_no_raw_url(monkeypatch, capsys):
    from botocore.exceptions import EndpointConnectionError

    def boom(args):
        raise EndpointConnectionError(endpoint_url="https://s3.amazonaws.com/bkt/agents/users/dev/jobs/x")

    assert _run(monkeypatch, ["sessions"], boom) == 2
    err = capsys.readouterr().err
    assert "offline" in err and "amazonaws.com" not in err
