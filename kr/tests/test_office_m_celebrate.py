"""kr office module "celebrate": served and registered, and its pure parts run in Node (what counts as a win or a loss, the confetti)."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-celebrate.js").read_text(encoding="utf-8")


def test_m_celebrate_is_served_and_registers():
    check_module_is_served_and_registers("celebrate")


def test_source_never_builds_html_or_reaches_the_network():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "http://", "https://"):
        assert bad not in SOURCE


def test_source_runs_and_copies_nothing():
    for bad in ("clipboard", "eval(", "new Function", "/api/"):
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


def test_a_flow_is_integrated_only_by_a_successful_integrate_step():
    got = node_run(
        "const f = (step, code, initial) => T.winOf('job:finished', { initial, job: { flow: 'ship', step, exit_code: code } });"
        "return [f('integrate', 0, false), f('integrate', 1, false), f('work', 0, false), f('integrate', 0, true),"
        " T.winOf('job:finished', { job: { flow: null, step: 'integrate', exit_code: 0 } }), T.winOf('job:finished', { job: null }), T.winOf('x', null)];"
    )
    assert got == ["flow", None, None, None, None, None, None]


def test_a_fan_batch_wins_when_all_done_without_a_failure():
    got = node_run(
        "const f = (batch, b, initial) => T.winOf('batch:done', { initial, job: { batch }, batch: b });"
        "return [f('fan 4a1b', { total: 3, failed: 0 }, false), f('fan 4a1b', { total: 3, failed: 1 }, false), f('flow x', { total: 3, failed: 0 }, false),"
        " f('fan 4a1b', { total: 0, failed: 0 }, false), f('fan 4a1b', { total: 3, failed: 0 }, true), f('fanatic', { total: 1, failed: 0 }, false)];"
    )
    assert got == ["fan", None, None, None, None, None]


def test_a_failed_flow_or_fan_job_rings_the_alarm_and_a_plain_job_does_not():
    got = node_run(
        "return [T.lossOf({ job: { flow: 'ship', batch: 'flow ship' } }), T.lossOf({ job: { batch: 'fan 1' } }), T.lossOf({ job: { batch: null } }),"
        " T.lossOf({ job: { batch: 'fan 1' }, initial: true }), T.lossOf({ job: null }), T.lossOf(null)];"
    )
    assert got == [True, True, False, False, False, False]


def test_confetti_falls_once_inside_the_office_and_is_gone_at_the_end():
    got = node_run(
        "const out = { early: 0, mid: 0, end: 0, inside: true, colours: new Set() };"
        "for (let i = 0; i < T.PIECES; i++) {"
        " if (T.piece(i, 0).live) out.early++; if (T.piece(i, T.CONFETTI_MS / 2).live) out.mid++; if (T.piece(i, T.CONFETTI_MS).live) out.end++;"
        " const p = T.piece(i, T.CONFETTI_MS / 3); if (p.x < -8 || p.x > 808) out.inside = false; out.colours.add(p.c); }"
        "out.colours = out.colours.size; return out;"
    )
    assert got["early"] == 0 and got["end"] == 0 and got["mid"] > 20
    assert got["inside"] and got["colours"] == 6


def test_the_alarm_flashes_and_stays_lit_under_reduced_motion():
    got = node_run("const s = new Set(); for (let t = 0; t < 2; t += 0.1) s.add(T.alarmLit(t, false)); const r = new Set(); for (let t = 0; t < 2; t += 0.1) r.add(T.alarmLit(t, true)); return [s.size, Array.from(r)];")
    assert got == [2, [True]]


def test_job_text_is_cleaned_and_cut():
    got = node_run("return [T.clean('a\\u202eb\\u0007c', 10), T.clean('x'.repeat(50), 10).length, T.clean(null, 5), T.bannerText('flow'), T.bannerText('fan')];")
    assert got == ["abc", 10, "", "FLOW INTEGRATED", "FAN BATCH DONE"]
