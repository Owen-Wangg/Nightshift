"""kr office module "weather": it is served and registers; the sky, the seasons and the drawing run against a fake page in Node."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-weather.js").read_text(encoding="utf-8")


def test_m_weather_is_served_and_registers():
    check_module_is_served_and_registers("weather")


def test_source_follows_the_office_rules():
    assert "innerHTML" not in SOURCE and "outerHTML" not in SOURCE and "insertAdjacentHTML" not in SOURCE
    assert not re.search(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|navigator\.geolocation|import\()", SOURCE)
    assert not re.search(r"https?://", SOURCE)  # no weather service, ever
    assert not re.search(r"\b(requestAnimationFrame|setInterval|setTimeout)\b", SOURCE)
    assert "Math.random" not in SOURCE  # the sky of a day is deterministic
    assert "localStorage" not in SOURCE  # only api.prefs
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", SOURCE)  # colours come from api.theme


HARNESS = r"""
const prefsMem = {}, handlers = {}, regions = [];
global.window = { krOffice: null, krDemo: null };
let mod, now = new Date(2026, 5, 15, 12, 0).getTime(), still = '', reduced = false, loungeState = 'ok';
global.krOffice = global.window.krOffice = { register: m => { mod = m; return true; }, modules: () => [{ name: 'lounge', state: loungeState }] };
eval(require('fs').readFileSync(0, 'utf8'));
const theme = new Proxy({}, { get: (_, k) => 'c:' + String(k) });
const api = { theme, now: () => now, flag: k => (k === 'still' ? still : ''), reduced: () => reduced, demo: { active: false },
  on(n, f) { (handlers[n] = handlers[n] || []).push(f); return () => {}; },
  prefs: { get: (k, d) => (k in prefsMem ? prefsMem[k] : d), set(k, v) { prefsMem[k] = v; (handlers.pref || []).forEach(f => f({ key: k, value: v })); } },
  regions: { add(r) { const o = { r, removed: false, remove() { o.removed = true; regions.splice(regions.indexOf(o), 1); }, update(p) { Object.assign(o.r, p); } }; regions.push(o); return o; } },
  el: (tag, props, kids) => ({ tag, props, kids }), panel: { open() {} } };
const recorder = () => { const rects = []; let fill = '', alpha = 1; const c = { save() {}, restore() {}, beginPath() {}, clip() {}, rect() {},
  set fillStyle(v) { fill = v; }, set globalAlpha(v) { alpha = v; }, fillRect(x, y, w, h) { rects.push({ x, y, w, h, fill, alpha }); } }; return { c, rects }; };
const out = {};
const setup = () => { for (const k of Object.keys(prefsMem)) delete prefsMem[k]; regions.length = 0; mod.init(api); };
const frame = (t = 0) => { const r = recorder(); mod.drawFront(r.c, t, api); return r.rects; };
const label = id => (regions.find(o => o.r.id === id) || { r: {} }).r.label;
setup();
out.regions = regions.map(o => o.r.id).sort();
// the same date always gives the same sky and a fixed list of days covers every kind of weather per season
const seen = {};
for (const [name, month] of [['winter', 0], ['spring', 3], ['summer', 6], ['autumn', 9]]) {
  seen[name] = {};
  for (let d = 1; d <= 28; d++) { now = new Date(2026, month, d, 12).getTime(); handlers.pref[0]({}); const l = label('window-ceo'); const m = /: (\w+), (\w+) day/.exec(l); seen[name][m[2]] = (seen[name][m[2]] || 0) + 1; if (m[1] !== name) throw new Error('season ' + l); }
}
out.seen = Object.fromEntries(Object.entries(seen).map(([k, v]) => [k, Object.keys(v).sort()]));
now = new Date(2026, 5, 15, 12).getTime(); handlers.pref[0]({});
const a = label('window-ceo'); handlers.pref[0]({}); out.stable = a === label('window-ceo');
// pref overrides
api.prefs.set('weather-sky', 'rain'); api.prefs.set('weather-season', 'autumn');
out.override = label('window-ceo');
// drawing stays inside the pane and the sill of each window
const inside = (rects, boxes) => rects.every(r => boxes.some(b => r.x >= b.x && r.y >= b.y && r.x + r.w <= b.x + b.w && r.y + r.h <= b.y + b.h));
const BOXES = [{ x: 116, y: 45, w: 44, h: 28 }, { x: 908, y: 140, w: 28, h: 21 }];
out.inside = [];
for (const sky of ['sun', 'clouds', 'rain', 'snow']) for (const season of ['winter', 'spring', 'summer', 'autumn']) for (const hour of ['day', 'evening', 'night']) for (const t of [0, 3.3, 41.7]) {
  api.prefs.set('weather-sky', sky); api.prefs.set('weather-season', season); api.prefs.set('ambience-time', hour);
  out.inside.push(inside(frame(t), BOXES));
}
// reduced motion and still: frames do not change with t; rain moves otherwise
api.prefs.set('ambience-time', 'day'); api.prefs.set('weather-sky', 'rain'); api.prefs.set('weather-season', 'spring');
const key = rs => JSON.stringify(rs);
out.movesNormally = key(frame(0)) !== key(frame(0.5));
reduced = true; out.calmReduced = key(frame(0)) === key(frame(0.5)); reduced = false;
// off pref: nothing drawn and no regions
api.prefs.set('weather', false);
out.offDraws = frame(0).length; out.offRegions = regions.length;
api.prefs.set('weather', true);
out.onRegions = regions.length;
// the lounge window needs the lounge module and its room
loungeState = 'off'; handlers.tick[0]({}); out.noLounge = regions.map(o => o.r.id).sort(); out.noLoungeDraw = inside(frame(0), [BOXES[0]]);
loungeState = 'ok'; api.prefs.set('lounge', false); out.hiddenLounge = regions.map(o => o.r.id).sort(); api.prefs.set('lounge', true);
// snow cap on the sill in winter, nothing in summer
const sillRects = (season) => { api.prefs.set('weather-season', season); api.prefs.set('weather-sky', 'sun'); return frame(0).filter(r => r.y >= 68 && r.y < 74 && r.x >= 116 && r.fill === 'c:paper').length; };
out.sill = { winter: sillRects('winter') > 0, summer: sillRects('summer') > 0 };
// #still=1 fixes the date: Tue 8 Dec 2026 is winter, whatever the clock says
still = '1'; for (const k of Object.keys(prefsMem)) delete prefsMem[k]; regions.length = 0; handlers.pref = []; handlers.tick = []; mod.init(api);
out.still = label('window-ceo');
// the demo page carries its own look
still = ''; for (const k of Object.keys(prefsMem)) delete prefsMem[k]; regions.length = 0; handlers.pref = []; handlers.tick = [];
api.demo.active = true; global.window.krDemo = { weather: { season: 'winter', sky: 'snow' } }; mod.init(api);
out.demo = label('window-ceo');
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def result():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    done = subprocess.run([node, "-e", HARNESS], input=SOURCE, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_two_windows_get_a_button(result):
    assert result["regions"] == ["window-ceo", "window-lounge"]


def test_every_season_has_its_own_weather_and_a_day_is_stable(result):
    assert result["stable"] is True
    assert "snowy" in result["seen"]["winter"]
    assert "snowy" not in result["seen"]["summer"] and "snowy" not in result["seen"]["spring"] and "snowy" not in result["seen"]["autumn"]
    assert "sunny" in result["seen"]["summer"] and "rainy" in result["seen"]["autumn"]


def test_prefs_override_the_sky_and_the_season(result):
    assert result["override"] == "Weather in the CEO window: autumn, rainy day"


def test_drawing_stays_on_the_windows_and_their_sills(result):
    assert result["inside"] and all(result["inside"])
    assert result["noLoungeDraw"] is True


def test_motion_stops_under_reduced_motion(result):
    assert result["movesNormally"] is True
    assert result["calmReduced"] is True


def test_pref_off_removes_the_weather(result):
    assert result["offDraws"] == 0 and result["offRegions"] == 0
    assert result["onRegions"] == 2


def test_the_break_room_window_follows_the_lounge(result):
    assert result["noLounge"] == ["window-ceo"]
    assert result["hiddenLounge"] == ["window-ceo"]


def test_winter_has_snow_on_the_sill_and_summer_has_none(result):
    assert result["sill"] == {"winter": True, "summer": False}


def test_still_fixes_the_date_and_demo_shows_snow(result):
    assert result["still"].startswith("Weather in the CEO window: winter, ")
    assert result["demo"] == "Weather in the CEO window: winter, snowy day"
