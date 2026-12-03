"""Cross-OS output of `kr completion`: LF line endings on Windows and a zsh script that loads compinit."""

import io
import shutil
import subprocess
import sys

from kiro_remote import cli, extras


def test_completion_is_written_with_lf_even_when_stdout_translates_newlines(monkeypatch):
    raw = io.BytesIO()
    fake = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")  # what Windows text mode does
    monkeypatch.setattr(sys, "stdout", fake)
    assert cli.main(["completion", "bash"]) == 0
    fake.flush()
    data = raw.getvalue()
    assert b"_kr_complete" in data
    assert b"\r" not in data


def test_zsh_script_loads_compinit_before_bashcompinit():
    script = extras.completion_script("zsh", {})
    assert script.index("compinit && compinit") < script.index("bashcompinit && bashcompinit")


import pytest


@pytest.mark.skipif(shutil.which("bash") is None or sys.platform == "win32",
                    reason="needs a POSIX bash (on Windows `bash` may be the WSL launcher)")
def test_bash_script_has_no_bash4_features_and_parses():
    words, values = cli._completion_tables(cli._parser())
    script = extras.completion_script("bash", words, values)
    for banned in ("declare -A", "mapfile", "readarray", "&>>", ";&", ";;&"):
        assert banned not in script
    assert "\r" not in script
    done = subprocess.run(["bash", "-n"], check=False, input=script, text=True, capture_output=True)
    assert done.returncode == 0, done.stderr
