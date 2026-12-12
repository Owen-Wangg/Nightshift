"""kr office module "clutter": served, registers, follows the module rules and its level function is right."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def source() -> str:
    return STATIC.joinpath("m-clutter.js").read_text(encoding="utf-8")


def test_m_clutter_is_served_and_registers():
    check_module_is_served_and_registers("clutter")


def test_m_clutter_keeps_to_the_module_rules():
    js = source()
    assert "innerHTML" not in js and "fetch(" not in js and "XMLHttpRequest" not in js
    assert not re.search(r"#[0-9a-fA-F]{3,8}['\"]", js)  # colours come from api.theme
    assert "prefs.get(PREF, true)" in js and "reduced()" in js and "document.hidden" in js


def test_m_clutter_level_grows_with_time_and_tools_and_clears_when_the_job_ends():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ("let mod; global.krOffice = { register: m => { mod = m; } }; global.window = {};"
              "eval(require('fs').readFileSync(0, 'utf8'));"
              "mod.init({ debug: () => true, demo: { active: false }, theme: {}, prefs: { get: (k, d) => d }, reduced: () => true,"
              " flag: () => false, jobs: () => [], desks: () => [], on() {}, scene: { add() {} }, rect() {} });"
              "const L = window.__krClutter.level;"
              "console.log(JSON.stringify([L({ state: 'running', elapsed: 10, tools: 1 }), L({ state: 'running', elapsed: 200, tools: 9 }),"
              " L({ state: 'blocked', elapsed: 700, tools: 999 }), L({ state: 'finished', elapsed: 700, tools: 30 }),"
              " L({ state: 'failed', elapsed: 700, tools: 30 }), L({ state: 'stale', elapsed: 700, tools: 30 }), L(null),"
              " L({ state: 'running', elapsed: 'x', tools: null })]));")
    done = subprocess.run([node, "-e", script], input=source(), check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    zero = {"cups": 0, "sheets": 0}
    assert json.loads(done.stdout) == [zero, {"cups": 1, "sheets": 2}, {"cups": 2, "sheets": 8}, zero, zero, zero, zero, zero]


def test_m_clutter_parses_with_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "--check", str(STATIC.joinpath("m-clutter.js"))], check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_m_clutter_draws_two_plants_and_a_sleeping_cat_that_never_walks():
    js = source()
    assert "PLANTS = [[12, 206], [790, 206]]" in js and "function drawCat" in js and "function drawPlant" in js
    assert "bed = [bx, by]" in js  # the cat sleeps at the aisle crossing nearest to the busiest running desk
    assert "moveCat" not in js and "walk" not in js.lower().replace("never walks", "")
