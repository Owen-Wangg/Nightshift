"""The CLI starts as ns, night or kr, and tells you which name it was started as."""

import re
import sys
from pathlib import Path

import pytest

from nightshift import cli, extras

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


@pytest.mark.parametrize("argv0,expected", [
    ("ns", "ns"), ("night", "night"), ("kr", "kr"),
    ("C:\\Users\\a\\.local\\bin\\ns.exe", "ns"), ("/home/a/.local/bin/NIGHT", "night"),
    ("pytest", "ns"), ("", "ns"), ("/x/cli.py", "ns"),
])
def test_prog_follows_the_name_it_was_started_as(monkeypatch, argv0, expected):
    monkeypatch.setattr(sys, "argv", [argv0])
    assert cli._prog() == expected


def test_version_and_usage_show_the_typed_name(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ns"])
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert capsys.readouterr().out.startswith("ns ")
    with pytest.raises(SystemExit):
        cli.main(["nonsense-command"])
    assert "usage: ns" in capsys.readouterr().err


def test_all_three_names_are_console_scripts():
    text = PYPROJECT.read_text(encoding="utf-8")
    for name in cli._COMMAND_NAMES:
        assert re.search(rf'^{name} = "nightshift\.cli:main"\s*$', text, re.MULTILINE), name


def test_completion_registers_every_name():
    script = extras.completion_script("bash", {"run": ["--bg"]})
    assert "complete -F _kr_complete kr ns night\n" in script