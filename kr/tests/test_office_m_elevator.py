"""kr office module "elevator": served, registers, and its session logic (run in Node against a fake krOffice)."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

from kiro_remote import commands


def test_m_elevator_is_served_and_registers():
    check_module_is_served_and_registers("elevator")


NODE_SCRIPT = r"""
let def = null, panel = null;
const handlers = {}, regs = [], copied = [], rects = [], texts = [];
const node = (tag, props, kids) => ({ tag, props: props || {}, kids: [].concat(kids || []), appendChild(k) { this.kids.push(k); } });
const text = n => (typeof n === 'string' ? n : (n.props.text || '') + ' ' + n.kids.map(text).join(' '));
const find = (n, f) => (f(n) ? [n] : []).concat(...n.kids.map(k => find(k, f)));
global.krOffice = { register: m => { def = m; return true; } };
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: t => { copied.push(t); return Promise.resolve(); } } }, configurable: true });
eval(require('fs').readFileSync(0, 'utf8'));
const sid = c => (c + c + c).padEnd(40, c);
let session = { sessions: [
  { id: sid('a'), probably_alive: true, current: true, idle_seconds: 120, age_seconds: 4000, mode: 'run' },
  { id: sid('b'), probably_alive: true, current: false, idle_seconds: 900, age_seconds: 7200, mode: 'fan' },
  { id: 'bad id; rm -rf /', probably_alive: false, current: false, idle_seconds: null, age_seconds: null } ],
  idle_timeout: 3600, job_sessions: { j1: sid('b'), j2: sid('a'), j3: sid('b') } };
let jobs = [{ id: 'j1', short: '<b>1</b>', role: 'dev', state: 'running' }, { id: 'j2', short: 'j2', role: 'dev', state: 'running' }];
const api = { theme: { roles: { dev: '#111' }, accent: '#1', paper: '#2', muted: '#3', panel: '#5', panelEdge: '#6', metal: '#7', good: '#9', stale: '#a',
    info: '#b', wall: '#e', wallDark: '#f', glass: '#3' },
  now: () => Date.now(), demo: { active: false }, rooms: { get: () => ({ x: 1208, y: 260, w: 184, h: 116 }) }, css() {}, jobs: () => jobs, reduced: () => true, flag: () => '',
  debug: () => false, session: () => JSON.parse(JSON.stringify(session)), el: node,
  panel: { open(o) { const body = node('div'); o.build(body); panel = body; return { close() {} }; } },
  regions: { add(s) { const r = Object.assign({}, s); regs.push(r); return { update(p) { Object.assign(r, p); }, remove() {} }; } },
  on(n, f) { handlers[n] = f; }, rect(x, y, w, h) { rects.push([x, y, w, h]); }, text(s) { texts.push(String(s)); } };
const out = {};
def.init(api);
handlers.tick({});
out.label = regs[0].label;
def.drawBehind({}, 0);
out.ids = texts.filter(s => /^[a-z?]{8}$|^bad\?id/.test(s));
let inside = rects.every(([x, y, w, h]) => x >= 1208 - 2 && y >= 260 - 2 && x + w <= 1208 + 184 + 2 && y + h <= 260 + 116 + 2);
out.inside = inside;
const ride = (name, job) => { handlers[name]({ job, initial: false }); };
ride('job:new', { id: 'j2', short: 'j2', role: 'dev' });   // current session: no ride
out.ridesCurrent = 0;
ride('job:finished', { id: 'j1', short: '<b>1</b>', role: 'dev' });   // other session: rides to floor 2
ride('job:finished', { id: 'j9', short: 'j9', role: 'dev' });   // unknown job: no ride
handlers['job:new']({ job: { id: 'j3', short: 'j3', role: 'dev' }, initial: true });   // old job on the first poll: no ride
regs[0].onClick();
const t = text(panel);
out.panel = t;
out.cmds = find(panel, n => n.tag === 'code').map(n => n.props.text);
find(panel, n => n.tag === 'button')[1].props.on.click();
out.copied = copied;
out.rides = (t.match(/ rides/g) || []).length;
def.drawBehind({}, 1);   // must not throw
session = { sessions: [] };
handlers.tick({});
def.drawBehind({}, 2);
regs[0].onClick();
out.empty = text(panel);
console.log(JSON.stringify(out));
"""


def test_floors_rides_and_the_copy_only_stop_command():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (STATIC / "m-elevator.js").read_text(encoding="utf-8")
    done = subprocess.run([node, "-e", NODE_SCRIPT], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got["label"].startswith("Elevator: 3 sessions, 2 probably alive")
    assert got["inside"] is True  # every rectangle stays in the room (plus its 2 px frame)
    assert got["cmds"] == ["kr stop --session " + "a" * 40, "kr stop --session " + "b" * 40]  # the odd id gets no command
    assert got["copied"] == ["kr stop --session " + "b" * 40]  # the button only copies
    assert "probably ended" in got["panel"] and "no command is offered" in got["panel"]
    assert "Floor 3 (current session)" in got["panel"] and "mode fan" in got["panel"]
    assert "1 running of 2 loaded jobs" in got["panel"] or "1 running of 1 loaded jobs" in got["panel"]
    assert "job ?b?1?/b? finished on floor 2" in got["panel"] and "<b>" not in got["panel"]  # job text is cleaned and stays text
    assert "j2 started" not in got["panel"] and "j9" not in got["panel"]  # current session, unknown job
    assert "no recorded session" in got["empty"]


def test_office_session_reply_maps_jobs_to_their_sessions(monkeypatch):
    seen = {}
    monkeypatch.setattr("kiro_remote.office.run_office", lambda *a, **k: seen.update(sessions=k["sessions"]) or 0)
    monkeypatch.setattr(commands, "_local_repo_slugs", list)
    state = commands.State()
    state.jobs = [commands.JobRecord("j20261203-100000-aaaaaa", "sess-1", "run", None, "x", 1.0)]
    monkeypatch.setattr(commands.State, "load", classmethod(lambda cls: state))
    ctx = type("C", (), {"s3": lambda self: None, "cfg": type("F", (), {"bucket": "b", "developer": "d", "profile": None, "idle_timeout": 3600})()})()
    assert commands.cmd_office(ctx, open_browser=False) == 0
    assert seen["sessions"]()["job_sessions"] == {"j20261203-100000-aaaaaa": "sess-1"}


def test_module_never_runs_a_command_and_uses_no_html():
    source = (STATIC / "m-elevator.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "fetch(", "XMLHttpRequest", "eval(", "api.refresh", "WebSocket"):
        assert bad not in source
