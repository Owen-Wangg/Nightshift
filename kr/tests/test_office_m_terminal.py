"""kr office module "terminal": served and registered, and its pure parts (ANSI, chunks, search) run in Node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-terminal.js").read_text(encoding="utf-8")


def test_m_terminal_is_served_and_registers():
    check_module_is_served_and_registers("terminal")


def test_source_never_builds_html_and_sends_nothing():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "XMLHttpRequest", "WebSocket", "sendBeacon", "http://", "https://",
                "method:", "'POST'", "eval("):
        assert bad not in SOURCE
    assert SOURCE.count("fetch(") == 1  # the one GET of the log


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


def test_ansi_colours_become_classes_and_the_state_carries_over_lines():
    got = node_run(
        "const st = T.newState();"
        "const a = T.parseLine('plain \\u001b[1;31mred bold\\u001b[0m after', st);"
        "const b = T.parseLine('\\u001b[32mgreen', st);"
        "const c = T.parseLine('still green \\u001b[39mdefault', st);"
        "return [a, b, c];"
    )
    assert got[0] == [{"t": "plain ", "k": ""}, {"t": "red bold", "k": "f1 b"}, {"t": " after", "k": ""}]
    assert got[1] == [{"t": "green", "k": "f2"}]
    assert got[2] == [{"t": "still green ", "k": "f2"}, {"t": "default", "k": ""}]


def test_bright_256_and_true_colour_codes_and_other_escapes():
    got = node_run(
        "const st = T.newState();"
        "return [T.parseLine('\\u001b[91mx\\u001b[38;5;2my\\u001b[38;5;200mz\\u001b[38;2;1;2;3mw\\u001b[44mv', st),"
        " T.parseLine('a\\u001b[2Kb\\u001b[?25lc\\u001b]0;title', T.newState())];"
    )
    assert [s["k"] for s in got[0]] == ["f9", "f2", "f2", "f2", "f2 g4"]
    assert "".join(s["t"] for s in got[1]) == "abc0;title"  # the leftover of an unknown escape is shown, the escape itself never
    assert all("\x1b" not in s["t"] for s in got[1])


def test_the_servers_literal_escape_is_read_like_a_real_one():
    got = node_run("return T.parseLine('\\\\u001b[31mred\\\\u001b[0m ok', T.newState());")
    assert got == [{"t": "red", "k": "f1"}, {"t": " ok", "k": ""}]


def test_carriage_return_keeps_the_last_redraw_and_text_stays_text():
    got = node_run("return [T.parseLine('10%\\r50%\\r100%', T.newState()), T.parseLine('<img src=x onerror=alert(1)>', T.newState())];")
    assert got[0] == [{"t": "100%", "k": ""}]
    assert got[1] == [{"t": "<img src=x onerror=alert(1)>", "k": ""}]


def test_chunks_join_the_unfinished_line():
    got = node_run(
        "const a = T.splitChunk('', 'one\\ntw', false); const b = T.splitChunk(a.partial, 'o\\r\\nthree', false);"
        "const c = T.splitChunk(b.partial, '', true); return [a, b, c];"
    )
    assert got[0] == {"lines": ["one"], "partial": "tw"}
    assert got[1] == {"lines": ["two"], "partial": "three"}
    assert got[2] == {"lines": ["three"], "partial": ""}


def test_search_finds_every_case_insensitive_hit_and_cuts_the_segments():
    got = node_run(
        "const segs = [{ t: 'an Error: ', k: '' }, { t: 'error again', k: 'f1' }];"
        "const hits = T.findHits('an Error: error again', 'error');"
        "return [hits, T.findHits('abc', ''), T.markSegments(segs, hits, 5, 3)];"
    )
    assert got[0] == [3, 10]
    assert got[1] == []
    assert got[2] == [
        {"t": "an ", "k": "", "hit": -1},
        {"t": "Error", "k": "", "hit": 3},
        {"t": ": ", "k": "", "hit": -1},
        {"t": "error", "k": "f1", "hit": 4},
        {"t": " again", "k": "f1", "hit": -1},
    ]


def test_a_hit_across_two_segments_is_cut_in_two():
    got = node_run("return T.markSegments([{ t: 'ab', k: '' }, { t: 'cd', k: 'f1' }], [1], 2, 0);")
    assert got == [{"t": "a", "k": "", "hit": -1}, {"t": "b", "k": "", "hit": 0}, {"t": "c", "k": "f1", "hit": 0}, {"t": "d", "k": "f1", "hit": -1}]


def test_job_label_is_short_and_has_the_state():
    got = node_run("return [T.jobLabel({ id: 'j1-abcd', short: 'abcd', state: 'finished', exit_code: 1, summary: 'x'.repeat(90) }), T.jobLabel({ id: 'j2-ef12', state: 'running' })];")
    assert got[0] == "abcd failed " + "x" * 40
    assert got[1] == "ef12 running"
