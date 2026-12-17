"""ns CLI: completion from the argparse tree, parse-time validation, BrokenPipe and error fallback."""

import shutil
import subprocess
import sys
from unittest.mock import patch

import pytest

from nightshift import cli, extras
from nightshift.config import NsError


def _script():
    words, values = cli._completion_tables(cli._parser())
    return extras.completion_script("bash", words, values)


def _complete(tmp_path, *words):
    """Words the generated bash script offers for `ns <words>`; the last word is the one being typed."""
    path = tmp_path / "c.sh"
    path.write_text(_script())
    quoted = " ".join(f"'{w}'" for w in ("ns", *words))
    driver = f"source {path}\nCOMP_WORDS=({quoted})\nCOMP_CWORD=$(( ${{#COMP_WORDS[@]}} - 1 ))\n_ns_complete\necho \"${{COMPREPLY[*]}}\"\n"
    out = subprocess.run(["bash", "-c", driver], capture_output=True, text=True, check=True).stdout
    return out.split()


needs_bash = pytest.mark.skipif(shutil.which("bash") is None or sys.platform == "win32",
                                reason="needs a POSIX bash that can source a native temp path")


@needs_bash
def test_completes_nested_admin_flags(tmp_path):
    assert _complete(tmp_path, "admin", "deploy-base", "--pre") == ["--prefix"]
    assert "--allow-dirty" in _complete(tmp_path, "admin", "build-image", "--a")
    assert _complete(tmp_path, "admin", "") == ["--help", "build-image", "deploy-base"]


@needs_bash
def test_completes_top_level_options_and_choices(tmp_path):
    assert _complete(tmp_path, "--ver") == ["--version"]
    assert "--help" in _complete(tmp_path, "--h")
    assert _complete(tmp_path, "run", "--role", "j") == ["judge"]
    assert _complete(tmp_path, "onboard", "--aws-access", "") == ["none", "view"]
    assert _complete(tmp_path, "completion", "z") == ["zsh"]


def test_completion_tables_follow_the_parser():
    words, values = cli._completion_tables(cli._parser())
    assert "admin deploy-base" in words and "--prefix" in words["admin deploy-base"]
    assert set(values["run --role"]) == set(cli.ROLE_CHOICES)
    assert "--version" in words[""]


def test_completion_script_rejects_unknown_shell():
    with pytest.raises(NsError, match="Supported shells"):
        extras.completion_script("fish", {})


@pytest.mark.parametrize("argv", [
    ["onboard", "--idle-timeout", "59"], ["onboard", "--idle-timeout", "28801"], ["onboard", "--idle-timeout", "x"],
    ["onboard", "--monthly-budget", "-1"], ["onboard", "--monthly-budget", "nan"],
    ["onboard", "--monthly-budget", "inf"], ["upgrade", "--monthly-budget", "nan"],
    ["fan", "p.txt", "--max-jobs", "0"], ["fan", "p.txt", "--max-jobs", "-3"],
])
def test_bad_numbers_rejected_by_the_parser(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli._parser().parse_args(argv)
    assert exit_info.value.code == 2
    capsys.readouterr()


def test_good_numbers_accepted():
    args = cli._parser().parse_args(["onboard", "--idle-timeout", "60", "--monthly-budget", "0"])
    assert args.idle_timeout == 60 and args.monthly_budget == 0
    assert cli._parser().parse_args(["fan", "p.txt", "--max-jobs", "1"]).max_jobs == 1


def test_role_help_lists_judge():
    assert "ops or judge" in cli._parser().format_help() or "judge" in cli._parser()._subparsers._group_actions[0].choices["run"].format_help()


def test_broken_pipe_with_closed_stdout_still_returns_zero():
    class NoFileno:
        def fileno(self):
            raise ValueError("I/O operation on closed file")

    with patch.object(cli, "_dispatch", side_effect=BrokenPipeError), patch.object(cli.sys, "stdout", NoFileno()):
        assert cli.main(["whoami"]) == 0


def test_unexpected_error_points_to_debug_and_report(capsys, monkeypatch):
    monkeypatch.delenv("NS_DEBUG", raising=False)
    with patch.object(cli, "_dispatch", side_effect=RuntimeError("boom")), \
            patch.object(cli.Config, "load", side_effect=NsError("none")):
        assert cli.main(["whoami"]) == 2
    err = capsys.readouterr().err
    assert "NS_DEBUG=1" in err and "issue tracker" in err
