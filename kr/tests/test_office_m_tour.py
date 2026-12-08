"""kr office module "tour": served and registered, and its pure parts and its card run against a fake page in Node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-tour.js").read_text(encoding="utf-8")


def test_m_tour_is_served_and_registers():
    check_module_is_served_and_registers("tour")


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


def test_every_office_step_has_a_rect_inside_the_office_and_text():
    steps = node_run("return T.STEPS;")
    assert len(steps) >= 12
    ids = [s["id"] for s in steps]
    assert len(set(ids)) == len(ids)
    for s in steps:
        assert s["title"] and len(s["text"]) > 40
        assert ("rect" in s) != ("room" in s)
        if "rect" in s:
            x, y, w, h = s["rect"]
            assert 0 <= x and 0 <= y and x + w <= 800 and y + h <= 390 and w > 0 and h > 0, s
    wanted = {"boards", "warroom", "servers", "ledger", "lobby", "gallery"}
    assert wanted <= set(ids)
    rooms = {s["room"] for s in steps if "room" in s}
    assert {"wall", "warroom", "serverroom", "lounge", "mailroom", "ledger", "gallery"} == rooms


def test_dim_bands_leave_the_rect_clear_and_cover_the_rest():
    got = node_run("return [T.dimBands([100, 50, 200, 100], 1200, 390), T.dimBands([0, 0, 1200, 390], 1200, 390)];")
    bands, full = got
    assert full == []
    area = sum(w * h for _, _, w, h in bands)
    assert area == 1200 * 390 - 200 * 100
    for x, y, w, h in bands:  # no band overlaps the lit rectangle
        assert x + w <= 100 or x >= 300 or y + h <= 50 or y >= 150


def test_clamp_step_and_the_auto_open_rule():
    assert node_run("return [T.clampStep(-3, 5), T.clampStep(2, 5), T.clampStep(99, 5), T.clampStep('x', 5)];") == [0, 2, 4, 0]
    got = node_run(
        "const f = o => T.shouldAutoOpen(Object.assign({ seen: false, still: false, automated: false, timeline: false }, o));"
        "return [f({}), f({ seen: true }), f({ still: true }), f({ automated: true })];"
    )
    assert got == [True, False, False, False]


def test_the_only_stored_value_is_the_boolean_flag():
    assert SOURCE.count("prefs.set(") == 1 and "prefs.set(SEEN, true)" in SOURCE
