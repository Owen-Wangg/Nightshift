"""kr office module "ambience": the stub is served and registers; the light, the panel and the sound run against a fake page in Node."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-ambience.js").read_text(encoding="utf-8")


def test_m_ambience_is_served_and_registers():
    check_module_is_served_and_registers("ambience")


def test_source_follows_the_office_rules():
    assert "innerHTML" not in SOURCE and "outerHTML" not in SOURCE and "insertAdjacentHTML" not in SOURCE
    assert not re.search(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon)\b", SOURCE)
    assert not re.search(r"\b(requestAnimationFrame|setInterval|setTimeout)\b", SOURCE)  # nothing moves on its own
    assert "localStorage" not in SOURCE  # only api.prefs
    assert not re.search(r"#[0-9a-fA-F]{6}\b", SOURCE.split("const CSS")[1].split("].join")[1])  # the code uses api.theme


HARNESS = r"""
const calls = [];
const prefsMem = {};
const handlers = {};
const mkEl = (tag, props, kids) => { const e = { tag, props: props || {}, kids: [].concat(kids || []), classList: { add() {} }, appendChild(k) { this.kids.push(k); }, focus() {}, addEventListener() {} }; return e; };
let header = mkEl('header');
global.document = { hidden: false, documentElement: { classList: { toggle(c, on) { calls.push(['class', c, on]); } }, setAttribute(k, v) { calls.push(['attr', k, v]); } },
  querySelector: () => header, createElement: () => ({ width: 0, height: 0, getContext: () => ({ fillRect() {} }) }), addEventListener() {}, removeEventListener() {} };
global.window = { krOffice: null };
global.location = { reload() {} };
let mod;
global.krOffice = global.window.krOffice = { register: m => { mod = m; return true; }, modules: () => [{ name: 'ambience', state: 'ok' }, { name: 'boards', state: 'ok' }, { name: 'share', state: 'off' }] };
eval(require('fs').readFileSync(0, 'utf8'));
const theme = new Proxy({}, { get: (_, k) => '#' + String(k).length.toString(16).padStart(2, '0') + '0000' });
let now = new Date(2026, 11, 3, 13, 0).getTime();
const api = { theme, now: () => now, flag: () => '', on(n, f) { (handlers[n] = handlers[n] || []).push(f); return () => {}; }, css() {},
  prefs: { get: (k, d) => (k in prefsMem ? prefsMem[k] : d), set(k, v) { prefsMem[k] = v; (handlers.pref || []).forEach(f => f({ key: k, value: v })); } },
  el: mkEl, panel: { open(o) { const body = mkEl('div'); o.build(body); calls.push(['panel', o.title, body]); } },
  desks: () => [{ pool: 'dev', x: 58, y: 312, w: 40, job: 'a' }, { pool: 'dev', x: 160, y: 312, w: 40, job: 'b' }, { pool: 'qa', x: 546, y: 212, w: 54, job: null }] };
mod.init(api);
const rec = () => { const log = []; const c = { canvas: { width: 1600, height: 960 }, save() {}, restore() {}, beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, fill() {}, setTransform() {}, createPattern: () => ({}),
  set globalAlpha(v) {}, set fillStyle(v) {}, fillRect(x, y, w, h) { log.push([x, y, w, h]); } }; return { c, log }; };
const draw = () => { const r = rec(); mod.drawFront(r.c, 0, api); return r.log; };
const out = {};
out.header = header.kids.length === 1 && header.kids[0].props.id === 'kroExtras';
const full = l => l.some(r => r[2] === 800 && r[3] === 390);
out.dayDim = full(draw());
api.prefs.set('ambience-time', 'night');
out.nightDim = full(draw());
handlers.tick.forEach(f => f({ jobs: [{ id: 'a', state: 'running' }, { id: 'b', state: 'finished' }] }));
const lampHeads = draw().filter(r => r[2] === 4 && r[3] === 3);
out.lamps = lampHeads.map(r => [r[0], r[1]]);
api.prefs.set('ambience', false);
out.offDraws = draw().length;
api.prefs.set('ambience', true);
document.hidden = true; out.hiddenDraws = draw().length; document.hidden = false;
now = new Date(2026, 11, 3, 3, 0).getTime(); api.prefs.set('ambience-time', 'clock');
out.clockNight = full(draw());
now = new Date(2026, 11, 3, 3, 0).getTime() + 60000; out.stillNight = full(draw());
// panel: a switch for every module, sound off by default
header.kids[0].props.on.click();
const panel = calls.find(c => c[0] === 'panel')[2];
const texts = []; const walk = n => { if (!n || typeof n !== 'object') { if (typeof n === 'string') texts.push(n); return; } if (n.props && n.props.text) texts.push(n.props.text); (n.kids || []).forEach(walk); };
walk(panel);
out.texts = texts;
out.soundPref = api.prefs.get('ambience-sound', false);
out.themes = calls.filter(c => c[0] === 'attr').map(c => c[2]);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def result():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "-e", HARNESS], input=SOURCE, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_button_goes_into_the_header(result):
    assert result["header"] is True


def test_light_follows_the_time_of_day_and_the_pref(result):
    assert result["dayDim"] is False and result["nightDim"] is True
    assert result["offDraws"] == 0  # the lighting pref off: nothing is drawn (the default theme has no filter layer)
    assert result["hiddenDraws"] == 0  # a hidden tab draws nothing
    assert result["clockNight"] is True and result["stillNight"] is True


def test_only_a_desk_with_a_running_job_gets_a_lamp(result):
    assert result["lamps"] == [[58 + 20 - 5, 312 - 9]]


def test_the_panel_lists_every_module_and_sound_is_off_by_default(result):
    text = " | ".join(result["texts"])
    for name in ("ambience", "boards", "share"):
        assert name in text
    assert "(off by" not in text
    assert result["soundPref"] is False
    assert "Sound" in text and "Mute" in text and "Volume" in text
