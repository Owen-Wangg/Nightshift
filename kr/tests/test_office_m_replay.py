"""kr office module "replay": the module is served and registers, and its model (runs, desks, states at a time) is right."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_replay_is_served_and_registers():
    check_module_is_served_and_registers("replay")


def run_model(body: str):
    """Load m-replay.js against a fake krOffice and evaluate body with `model` in scope; returns its JSON value."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = STATIC.joinpath("m-replay.js").read_text(encoding="utf-8")
    script = ("let def; global.krOffice = { register: d => { def = d; return true; } };"
              "eval(require('fs').readFileSync(0, 'utf8'));"
              "const model = def.model, roles = { dev: '#111', board: '#222' };"
              "const J = (id, start, el, state, extra) => Object.assign({ id, short: id.slice(-4), role: 'dev', state, exit_code: state === 'finished' ? 0 : null,"
              " activity: 'tool', started_at: new Date(Date.parse('2026-12-03T10:00:00Z') + start * 1000).toISOString(), elapsed: el }, extra || {});"
              f"console.log(JSON.stringify((() => {{ {body} }})()));")
    done = subprocess.run([node, "-e", script], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_states_follow_the_time_and_the_input_is_not_changed():
    out = run_model(
        "const jobs = [J('a-aaaa', 0, 600, 'finished'), J('b-bbbb', 300, 100, 'finished', { exit_code: 1 }), J('c-cccc', 400, 50, 'running', { activity: 'blocked' })];"
        "const before = JSON.stringify(jobs); const m = model.build(jobs, roles); const t0 = m.lo;"
        "const at = s => model.snapshot(m, t0 + s * 1000).map(x => x.id.slice(0, 1) + ':' + x.state).join(',');"
        "return { before: before === JSON.stringify(jobs), lo: m.lo === Date.parse('2026-12-03T10:00:00Z'), span: (m.hi - m.lo) / 1000,"
        " none: at(-1), a: at(100), ab: at(350), bfail: at(402), gone: at(420), blocked: at(450), after: at(800), end: at(m.hi / 1000 - t0 / 1000) };")
    assert out["before"] and out["lo"]
    assert out["span"] == 600
    assert out["none"] == "" and out["a"] == "a:running"
    assert out["ab"] == "a:running,b:running"
    assert out["bfail"] == "a:running,b:failed,c:running"  # b ended at 400 and is walking out (5 s); c has started
    assert out["gone"] == "a:running,c:running"
    assert out["blocked"] == "a:running,c:blocked"  # c is open: after its last known time it shows its live state
    assert out["after"] == "c:blocked"  # the finished jobs have walked out; the running one stays


def test_desks_are_reused_and_overflow_is_not_drawn():
    out = run_model(
        "const jobs = []; for (let i = 0; i < 10; i++) jobs.push(J('o-' + String(i).padStart(4, '0'), i, 1000, 'running'));"
        "jobs.push(J('q-0001', 2000, 10, 'finished'));"
        "const m = model.build(jobs, roles);"
        "return { slots: m.items.map(i => i.slot) };")
    assert out["slots"][:8] == list(range(8))
    assert out["slots"][8:10] == [-1, -1]  # more runs than desks at once: not drawn (a +N count is)


def test_jobs_without_a_start_time_or_with_odd_data_are_skipped():
    out = run_model(
        "const m = model.build([J('a-aaaa', 0, 5, 'finished'), { id: 'x-xxxx', started_at: null }, { id: 'y-yyyy', started_at: 'junk' }, null, { state: 'running' },"
        " J('z-zzzz', 10, null, 'running')], roles);"
        "const e = model.build(undefined, roles);"
        "return { ids: m.items.map(i => i.id), noItems: e.items.length, minSpan: (m.hi - m.lo) >= 60000, ev: Array.from(m.events).length };")
    assert out["ids"] == ["a-aaaa", "z-zzzz"] and out["noItems"] == 0 and out["minSpan"]
    assert out["ev"] == 3  # the starts of both and the end of the finished one
