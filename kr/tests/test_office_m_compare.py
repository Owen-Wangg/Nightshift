"""kr office module "compare": served and registered; its pure parts (rows, Markdown, default pair) run in Node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-compare.js").read_text(encoding="utf-8")


def test_m_compare_is_served_and_registers():
    check_module_is_served_and_registers("compare")


def test_source_never_builds_html_or_reaches_the_network():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "http://", "https://"):
        assert bad not in SOURCE


def node_run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = (
        "let def; global.krOffice = { register: m => { def = m; return true; } };"
        "eval(require('fs').readFileSync(0, 'utf8'));"
        f"const T = def.testing; console.log(JSON.stringify((() => {{ {body} }})()));"
    )
    done = subprocess.run([node, "-e", script], input=SOURCE, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


A = {"id": "j1-aaaa", "short": "aaaa", "role": "dev", "repo": "acme/shop", "batch": "fan 1", "summary": "Add totals", "state": "finished",
     "exit_code": 0, "elapsed": 412, "branch": "agent/totals", "tests": {"passed": 52, "failed": 0},
     "result": {"diff": {"files": 4, "added": 96, "deleted": 12, "commits": 2}}}
B = {"id": "j2-bbbb", "short": "bbbb", "role": "dev", "repo": "acme/shop", "batch": "fan 1", "summary": "Add | totals\ntests", "state": "finished",
     "exit_code": 1, "elapsed": 3725, "elapsed_approx": True, "error_line": "error: 2 failed", "branch": None, "tests": {"passed": 40, "failed": 2},
     "result": {"diff": {"files": 1, "added": 3, "deleted": 0, "commits": 1}}}


def test_rows_show_each_field_and_mark_the_differences():
    rows = node_run(f"return T.rows({json.dumps(A)}, {json.dumps(B)});")
    by = {r[0]: r for r in rows}
    assert by["state"][1:] == ["done", "failed", True]
    assert by["exit reason"][1:] == ["exit 0 (ok)", "exit 1 (the agent or command failed): error: 2 failed", True]
    assert by["duration"][1:] == ["6m 52s", "~1h 2m", True]
    assert by["diff size"][1:] == ["4 files, +96 -12, 2 commits", "1 file, +3 -0, 1 commit", True]
    assert by["tests"][1:] == ["52 passed", "40 passed, 2 failed", True]
    assert by["branch"][1:] == ["agent/totals", "-", True]
    assert by["repo"][3] is False and by["batch"][3] is False


def test_missing_data_shows_a_dash_and_running_has_no_exit():
    run = {"id": "j3", "short": "cccc", "state": "running", "activity": "blocked", "exit_code": None, "elapsed": None}
    got = node_run(f"const r = T.rows({json.dumps(run)}, {json.dumps(run)}); return r.map(x => [x[0], x[1], x[3]]);")
    by = {r[0]: r for r in got}
    assert by["state"][1] == "blocked" and by["exit reason"][1] == "-" and by["duration"][1] == "-"
    assert by["diff size"][1] == "-" and by["tests"][1] == "-" and all(r[2] is False for r in got)


def test_markdown_escapes_pipes_and_newlines():
    text = node_run(f"return T.markdown({json.dumps(A)}, {json.dumps(B)});")
    lines = text.split("\n")
    assert lines[0] == "| | aaaa | bbbb |"
    summary = next(x for x in lines if x.startswith("| summary"))
    assert summary == "| summary | Add totals | Add \\| totals tests |"
    assert all("\n" not in x for x in lines)


def test_default_pair_prefers_the_open_job_then_the_batch():
    jobs = [{"id": f"j{n}", "batch": "x" if n % 2 else None} for n in range(1, 6)]
    got = node_run(
        f"const j = {json.dumps(jobs)};"
        "return [T.pickPair(j, '', ''), T.pickPair(j, 'x', ''), T.pickPair(j, '', 'j3'), T.pickPair(j, '', 'j2'), T.pickPair([], '', '')];"
    )
    assert got == [["j5", "j4"], ["j5", "j3"], ["j3", "j5"], ["j2", "j5"], ["", ""]]
