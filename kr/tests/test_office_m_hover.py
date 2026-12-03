"""kr office module "hover": the file is served and registers; the card rows, hit box and placement run in node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

from kiro_remote import office

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-hover.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const m = mods[0], i = JSON.parse(process.env.INPUT);
console.log(JSON.stringify({ rows: m.rows(i.job, i.extra), pick: m.pick(i.chars, i.p || { x: 0, y: 0 }), place: i.place && m.place(...i.place) }));
"""


def node_env(kw) -> dict:
    """A small environment for node. Windows node aborts (ncrypto::CSPRNG) without SYSTEMROOT, so keep it."""
    env = {"INPUT": json.dumps(kw), "PATH": ""}
    for key in ("SYSTEMROOT", "SystemRoot"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def run(**kw):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=node_env(kw), check=False, capture_output=True,
                          text=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


JOB = {"id": "j1-7fcd", "short": "7fcd", "role": "dev", "summary": "Fix the flaky test\nsecond line", "state": "running", "activity": "tool",
       "elapsed": 90, "elapsed_approx": False, "last_tool": "Read a.py", "exit_code": None}


def test_m_hover_is_served_and_registers():
    check_module_is_served_and_registers("hover")


def test_card_rows_have_id_role_first_line_state_time_and_tool():
    r = run(job=JOB, extra=35)["rows"]
    assert r["title"] == "7fcd \u00b7 dev"
    assert r["list"] == [["Task", "Fix the flaky test"], ["State", "running (tool)"], ["Run time", "2m 5s"], ["Last tool", "Read a.py"]]


def test_finished_failed_stale_and_missing_fields():
    done = run(job=dict(JOB, state="finished", exit_code=1, elapsed=3700, last_tool=None))["rows"]["list"]
    assert done[1] == ["State", "finished (exit 1)"] and done[2] == ["Run time", "1h 1m"] and done[3] == ["Last tool", "-"]
    old = run(job=dict(JOB, state="stale", elapsed_approx=True, elapsed=30), extra=99)["rows"]["list"]
    assert old[2] == ["Run time", "~30s"]
    bare = run(job={"id": "abcd1234", "state": "running"})["rows"]
    assert bare["list"][0] == ["Task", "(no text)"] and bare["list"][2] == ["Run time", "-"]


def test_long_text_is_clipped_and_control_characters_removed():
    r = run(job=dict(JOB, summary="x" * 500, last_tool="a\x1b[31m" + "y" * 200))["rows"]["list"]
    assert len(r[0][1]) == 110 and r[0][1].endswith("\u2026")
    assert "\x1b" not in r[3][1] and len(r[3][1]) == 80


def test_pick_uses_the_office_click_box_and_prefers_the_lower_character():
    chars = [{"id": "a", "x": 100, "y": 100}, {"id": "b", "x": 105, "y": 110}]
    assert run(chars=chars, p={"x": 102, "y": 105})["pick"]["id"] == "b"
    assert run(chars=chars, p={"x": 102, "y": 80})["pick"]["id"] == "a"
    assert run(chars=chars, p={"x": 140, "y": 100})["pick"] is None


def test_place_keeps_the_card_inside_the_viewport():
    at = run(place=[790, 580, 200, 100, 800, 600])["place"]
    assert 4 <= at["x"] and at["x"] + 200 <= 796 and 4 <= at["y"] and at["y"] + 100 <= 596
    assert run(place=[10, 10, 200, 100, 800, 600])["place"] == {"x": 24, "y": 24}
    tiny = run(place=[5, 5, 300, 300, 200, 200])["place"]
    assert tiny == {"x": 4, "y": 4}


def test_source_uses_text_content_only_and_never_takes_the_pointer():
    assert "innerHTML" not in SOURCE and "fetch(" not in SOURCE and "XMLHttpRequest" not in SOURCE
    assert "pointer-events:none" in SOURCE


def test_server_sends_a_short_last_tool():
    lines = ["[tool] Read a.py", "[tool] status ok", "text"]
    assert office.classify(lines)["last_tool"] == "Read a.py"
    assert office.classify(["hello"])["last_tool"] is None
    assert len(office.classify(["[tool] " + "z" * 500])["last_tool"]) <= office.TOOL_CHARS
