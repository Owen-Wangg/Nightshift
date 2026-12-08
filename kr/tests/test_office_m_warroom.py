"""kr office module "warroom": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_warroom_is_served_and_registers():
    check_module_is_served_and_registers("warroom")


FAKE_API = r"""
const fs = require('fs');
let mod = null;
global.krOffice = { register: m => { mod = m; return true; } };
global.document = { hidden: false, getElementById: () => null };
eval(fs.readFileSync(0, 'utf8'));
const regions = [], handlers = {}, prefs = {};
const job = (id, batch, state, code, extra) => Object.assign({ id, short: id.slice(-4), batch, state, exit_code: code, activity: 'tool', role: 'dev', summary: 's', blocked: 0 }, extra || {});
const jobs = [];
for (const b of ['fan a', 'fan b', 'fan c', 'fan d', 'fan e']) jobs.push(job('j1-' + b.slice(-1) + '1', b, 'running', null), job('j1-' + b.slice(-1) + '2', b, 'finished', 0));
jobs.push(job('j1-z1', 'fan x\u202e\u0007y', 'running', null), job('j9-nobatch', null, 'running', null));
const log = [];
const api = {
  rooms: { get: () => ({ x: 808, y: 108, w: 232, h: 116 }) },
  theme: new Proxy({ roles: {} }, { get: (t, k) => (k in t ? t[k] : '#000') }),
  prefs: { get: (k, f) => (k in prefs ? prefs[k] : f), set: (k, v) => { prefs[k] = v; (handlers.pref || []).forEach(f => f({ key: k, value: v })); } },
  demo: { active: false, want() {} }, flag: () => '', refresh() {}, css() {}, reduced: () => true, jobs: () => jobs, openJob() {}, camera: { zoomTo() {}, reset() {} },
  panel: { open: o => { const el = { children: [], className: '', appendChild(c) { this.children.push(c); }, set textContent(v) { this.children = []; } }; log.push(o.title); return { el, close() {} }; } },
  el: () => ({ appendChild() {}, children: [] }), rect() {}, text() {},
  on: (n, f) => { (handlers[n] = handlers[n] || []).push(f); return () => {}; },
  regions: { add(spec) { const r = Object.assign({}, spec); regions.push(r); return { id: spec.id, update: p => Object.assign(r, p), remove() { regions.splice(regions.indexOf(r), 1); } }; } },
};
mod.init(api);
"""


def run_node(tail: str) -> object:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = STATIC.joinpath("m-warroom.js").read_text(encoding="utf-8")
    done = subprocess.run([node, "-e", FAKE_API + tail], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_m_warroom_caps_tables_at_three_and_counts_the_rest():
    out = run_node("console.log(JSON.stringify(regions.map(r => [r.id, r.label])));")
    ids = [r[0] for r in out]
    assert ids == ["warroom-table-0", "warroom-table-1", "warroom-table-2", "warroom-more"]
    assert "3 batches not shown" in out[3][1]
    assert out[0][1].startswith("Batch fan xy: 0 of 1 job done")  # the newest batch first, control characters removed
    assert all(" 1 of 2 jobs done" in r[1] for r in out[1:3])
    assert not any("nobatch" in r[1] for r in out)


def test_m_warroom_pref_off_removes_tables_and_offers_turn_on_and_strips_control_characters():
    out = run_node("api.prefs.set('warroom', false); const off = regions.map(r => r.id);"
                   "api.prefs.set('warroom', true); const on = regions.map(r => r.id);"
                   "console.log(JSON.stringify({ off, on, labels: regions.map(r => r.label) }));")
    assert out["off"] == ["warroom-on"]
    assert len(out["on"]) == 4
    assert not any("\u202e" in label or "\x07" in label for label in out["labels"])


def test_m_warroom_is_silent_without_batches():
    out = run_node("jobs.length = 0; handlers.tick.forEach(f => f({ jobs: [] })); console.log(JSON.stringify(regions.map(r => r.id)));")
    assert out == []
