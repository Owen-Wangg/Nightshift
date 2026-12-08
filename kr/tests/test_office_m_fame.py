"""kr office module "fame": the hall of fame computes five records from the loaded jobs and lists them in a panel."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_fame_is_served_and_registers():
    check_module_is_served_and_registers("fame")


NODE_SCRIPT = r"""
let def = null, tick = null, panel = null;
const added = [], calls = [];
const node = (tag, props, kids) => ({ tag, props: props || {}, kids: [].concat(kids || []), appendChild(k) { this.kids.push(k); } });
const text = n => (typeof n === 'string' ? n : (n.props.text || '') + ' ' + n.kids.map(text).join(' '));
global.krOffice = { register: m => { def = m; return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const J = (id, o) => Object.assign({ id, short: id.slice(-2), state: 'finished', exit_code: 0, elapsed: 100, role: 'dev',
  started_at: '2026-12-03T10:' + id.slice(-2) + ':00Z', summary: '<b>' + id + '</b>', result: null }, o);
const jobs = [J('j01', { elapsed: 50 }), J('j02', { elapsed: 30 }), J('j03', { exit_code: 1, elapsed: 5, result: { diff: { added: 5, deleted: 1 } } }),
  J('j04', { elapsed: 900, result: { diff: { added: 300, deleted: 20 } } }), J('j05', { elapsed: 40 }), J('j06', { elapsed: 41 }),
  J('j07', { state: 'running', exit_code: null, elapsed: 1 }), J('j08', { started_at: '2026-11-01T10:00:00Z', elapsed: 70 })];
const api = { theme: { roles: {}, accent: '#1', paper: '#2', muted: '#3', ink: '#4', panel: '#5', panelEdge: '#6', metal: '#7', bad: '#8', good: '#9',
    stale: '#a', info: '#b', warn: '#c', blocked: '#d', wall: '#e', wallDark: '#f', carpet: '#2' },
  rooms: { get: () => ({ x: 1208, y: 8, w: 184, h: 116 }) }, css() {}, jobs: () => jobs, reduced: () => true, el: node, openJob: id => calls.push(id),
  debug: () => false, camera: { zoomTo: () => null, reset() {} },
  panel: { open(o) { const body = node('div'); o.build(body); panel = body; return { close() {} }; }, close() {} },
  regions: { add(s) { const r = Object.assign({}, s); added.push(r); return { update(p) { Object.assign(r, p); }, remove() { added.splice(added.indexOf(r), 1); } }; } },
  on(n, f) { if (n === 'tick') tick = f; }, rect() {}, text() {} };
def.init(api);
def.drawBehind({}, 0);   // must not throw
added[0].onClick();
console.log(JSON.stringify({ out: text(panel), ids: added.map(r => r.id), inside: added.every(r => r.x >= 1208 && r.y >= 8 && r.x + r.w <= 1392 && r.y + r.h <= 124) }));
tick({ jobs: [], now: 0, changed: true });
added[0].onClick();
console.log(JSON.stringify({ out: text(panel), ids: added.map(r => r.id) }));
"""


def test_records_come_from_the_loaded_jobs_and_text_stays_text():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (STATIC / "m-fame.js").read_text(encoding="utf-8")
    done = subprocess.run([node, "-e", NODE_SCRIPT], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    full, empty = (json.loads(line) for line in done.stdout.splitlines())
    out = full["out"]
    assert full["ids"] == ["trophy-fast", "trophy-long", "trophy-diff", "trophy-streak", "trophy-day"] and full["inside"]
    assert "30s" in out and "j02" in out  # fastest clean job (j03 failed in 5s and does not count)
    assert "15m" in out and "j04" in out  # longest clean run
    assert "+320" in out  # biggest diff
    assert "x3" in out and "j06" in out  # j04, j05, j06 after the failed j03
    assert "7 jobs started on 2026-12-03" in out or "6 jobs started on 2026-12-03" in out  # the busiest day (running jobs count as started)
    assert "<b>j04</b>" in out  # job text is passed on as plain text
    assert "loaded in this window only" in out
    assert out.count("no record yet") == 0
    assert out.count("-") >= 1
    assert "no record yet" in empty["out"] and empty["out"].count("no record yet") == 5  # nothing loaded: five empty trophies, no job
