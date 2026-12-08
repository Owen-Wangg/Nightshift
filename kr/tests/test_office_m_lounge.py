"""kr office module "lounge": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_lounge_is_served_and_registers():
    check_module_is_served_and_registers("lounge")


NODE_SCRIPT = r"""
let def = null, tick = null, panel = null;
const added = [], calls = [];
const node = (tag, props, kids) => ({ tag, props: props || {}, kids: [].concat(kids || []), appendChild(k) { this.kids.push(k); } });
const text = n => (typeof n === 'string' ? n : (n.props.text || '') + ' ' + n.kids.map(text).join(' '));
global.krOffice = { register: m => { def = m; return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const J = (id, o) => Object.assign({ id, short: id.slice(-2), state: 'finished', exit_code: 0, elapsed: 100, blocked: 0, role: 'dev',
  started_at: '2026-12-03T10:' + id.slice(-2) + ':00Z', summary: '<b>' + id + '</b>', result: null }, o);
const jobs = [J('j01', { elapsed: 50 }), J('j02', { elapsed: 30, blocked: 3 }), J('j03', { exit_code: 1, result: { diff: { added: 5, deleted: 1 } } }),
  J('j04', { result: { diff: { added: 300, deleted: 20 } } }), J('j05', { state: 'running', exit_code: null, elapsed: 1 })];
const prefs = { v: {} };
const api = { theme: { roles: { dev: '#111' }, accent: '#1', paper: '#2', muted: '#3', ink: '#4', panel: '#5', panelEdge: '#6', metal: '#7', bad: '#8', good: '#9',
    stale: '#a', info: '#b', warn: '#c', blocked: '#d', wall: '#e', wallDark: '#f', floor: '#0', floorDark: '#1', carpet: '#2', glass: '#3', shadow: '#4' },
  demo: { active: true }, rooms: { get: () => ({ x: 808, y: 232, w: 232, h: 116 }) }, prefs: { get: (k, d) => (k in prefs.v ? prefs.v[k] : d), set(k, v) { prefs.v[k] = v; } },
  css() {}, jobs: () => jobs, now: () => Date.now(), reduced: () => true, el: node, openJob: id => calls.push(id), camera: { zoomTo: () => null, reset() {} },
  panel: { open(o) { const body = node('div'); o.build(body); panel = body; return { close() {} }; }, close() {} },
  regions: { add(s) { const r = Object.assign({}, s); added.push(r); return { update(p) { Object.assign(r, p); }, remove() { added.splice(added.indexOf(r), 1); } }; } },
  on(n, f) { if (n === 'tick') tick = f; }, rect() {}, text() {} };
def.init(api);
tick({ jobs, now: Date.now(), changed: true });
added.find(r => r.id === 'shelf').onClick();
const out = text(panel);
const coffee = added.find(r => r.id === 'coffee').label;
def.drawBehind({}, 0);   // must not throw
added.find(r => r.id === 'toggle').onClick();   // on -> off
console.log(JSON.stringify({ out, coffee, ids: added.map(r => r.id), pref: prefs.v.lounge }));
"""


def test_records_come_from_the_loaded_jobs_and_text_stays_text():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (STATIC / "m-lounge.js").read_text(encoding="utf-8")
    done = subprocess.run([node, "-e", NODE_SCRIPT], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    out = got["out"]
    assert "50s" not in out and "30s" in out  # fastest clean job j02
    assert "x2" in out  # j01, j02 are green, then j03 breaks the streak, j04 starts a new one: the longest is 2
    assert "+320" in out and "j04" in out  # the biggest diff
    assert "3 guard blocks" in out and "loaded in this window only" in out
    assert "<b>j04</b>" in out  # job text is passed on as plain text
    assert got["coffee"] == "Coffee counter: 4 jobs finished today"
    assert got["ids"] == ["toggle"] and got["pref"] is False  # the toggle turns the module off and keeps only the toggle region
