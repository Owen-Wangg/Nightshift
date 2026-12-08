"""kr office module "phone": served and registered; the row logic runs in Node; the source stays text-only."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-phone.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const m = mods[0], input = JSON.parse(process.env.INPUT);
console.log(JSON.stringify({ rows: m.rows(input.jobs), dur: input.durs.map(d => m.fmtDur(d)) }));
"""


def run_driver(jobs, durs=()):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    env = {"INPUT": json.dumps({"jobs": jobs, "durs": list(durs)}), "PATH": ""}
    env.update({k: os.environ[k] for k in ("SYSTEMROOT", "SystemRoot") if k in os.environ})  # Windows node aborts without it
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_m_phone_is_served_and_registers():
    check_module_is_served_and_registers("phone")


def test_source_never_builds_html_or_reaches_the_network_or_runs_commands():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "http://", "https://", "eval("):
        assert bad not in SOURCE, bad


def test_rows_map_the_five_states_newest_first():
    jobs = [
        {"id": "a1", "short": "a1", "role": "dev", "summary": "old", "state": "finished", "exit_code": 0, "started_at": "2026-12-01T10:00:00Z", "elapsed": 61},
        {"id": "b2", "short": "b2", "role": "qa", "summary": "new", "state": "running", "activity": "tool", "started_at": "2026-12-03T10:00:00Z", "elapsed": 5},
        {"id": "c3", "short": "c3", "role": "ops", "summary": "x", "state": "running", "activity": "blocked", "started_at": "2026-12-02T10:00:00Z"},
        {"id": "d4", "short": "d4", "role": "dev", "summary": "y", "state": "finished", "exit_code": 1, "started_at": "2026-12-02T09:00:00Z", "elapsed": 3700},
        {"id": "e5", "short": "e5", "role": "dev", "summary": "z", "state": "stale", "started_at": "2026-11-30T09:00:00Z"},
    ]
    rows = run_driver(jobs)["rows"]
    assert [r["id"] for r in rows] == ["b2", "c3", "d4", "a1", "e5"]
    assert [r["state"] for r in rows] == ["running", "blocked", "failed", "done", "stale"]
    assert [r["time"] for r in rows] == ["5s", "-", "1h 1m", "1m 1s", "-"]


def test_rows_survive_junk_and_cap_long_text():
    jobs = [None, 7, {"x": 1}, {"id": "j-long-1234", "summary": "s" * 500, "state": "running"}]
    rows = run_driver(jobs)["rows"]
    assert len(rows) == 1 and len(rows[0]["summary"]) == 160 and rows[0]["short"] == "1234" and rows[0]["role"] == "dev"
    assert run_driver("nope")["rows"] == []


def test_durations():
    assert run_driver([], [None, -4, 59, 60, 3600, "x"])["dur"] == ["-", "0s", "59s", "1m 0s", "1h 0m", "-"]
