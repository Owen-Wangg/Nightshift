"""kr office module "mailroom": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_mailroom_is_served_and_registers():
    check_module_is_served_and_registers("mailroom")


def source() -> str:
    return STATIC.joinpath("m-mailroom.js").read_text(encoding="utf-8")


def test_m_mailroom_keeps_to_the_module_rules():
    js = source()
    assert "innerHTML" not in js and "fetch(" not in js and "XMLHttpRequest" not in js
    assert not re.search(r"#[0-9a-fA-F]{3,8}['\"]", js)  # colours come from api.theme
    assert "prefs.get(PREF, true)" in js and "reduced()" in js and "document.hidden" in js


def test_m_mailroom_parses_with_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "--check", str(STATIC.joinpath("m-mailroom.js"))], check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
