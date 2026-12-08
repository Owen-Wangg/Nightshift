"""kr office module "wall": the file is served and registers; the counts and the drawing run against a fake api in node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-wall.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = []; const regions = []; const drawn = []; const rects = []; const handlers = {};
global.krOffice = { register: m => { mods.push(m); return true; } };
global.window = {}; global.document = { hidden: false, getElementById: () => null };
eval(require('fs').readFileSync(0, 'utf8'));
const input = JSON.parse(process.env.INPUT);
const prefs = Object.assign({}, input.prefs || {});
const api = {
  demo: { active: false }, theme: new Proxy({}, { get: () => '#fff' }), prefs: { get: (k, f) => (k in prefs ? prefs[k] : f), set: (k, v) => { prefs[k] = v; } },
  rooms: { get: () => ({ x: 808, y: 8, w: 384, h: 92 }) }, css() {}, debug: () => false, reduced: () => !!input.reduced,
  flag: n => (input.flags || {})[n] || '', now: () => input.now, jobs: () => input.jobs,
  on: (n, f) => { handlers[n] = f; },
  regions: { add: s => { const r = Object.assign({}, s, { remove() { regions.splice(regions.indexOf(r), 1); }, update(p) { Object.assign(r, p); } }); regions.push(r); return r; } },
  camera: { zoomTo: () => null, reset() {} },
  panel: { open: o => { const box = { kids: [], appendChild(c) { this.kids.push(c); } }; o.build(box); res.panel = JSON.stringify(box); return { close() {} }; } },
  el: (tag, p, kids) => ({ tag, p: p || {}, kids: kids || [], appendChild(c) { this.kids.push(c); } }),
  rect: (x, y, w, h) => { rects.push([x, y, w, h]); }, text: s => { drawn.push(s); },
};
const res = {};
mods[0].init(api);
mods[0].drawBehind(null, 0, api);
res.regions = regions.map(r => ({ id: r.id, label: r.label, x: r.x, y: r.y, w: r.w, h: r.h }));
res.drawn = drawn;
res.inside = rects.every(r => r[0] >= 808 - 8 && r[1] >= 8 - 10 && r[0] + r[2] <= 1192 && r[1] + r[3] <= 100);
const c = regions.find(r => r.id === 'clock'); if (c) c.onClick({});
res.count = mods[0].count(input.jobs, input.now, false);
console.log(JSON.stringify(res));
"""

NOW = 1_800_000_000_000  # an instant; the jobs below are dated relative to it
ISO = "%Y-%m-%dT%H:%M:%S"


def run_driver(**kw):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    env = dict(os.environ, INPUT=json.dumps(dict(kw, now=NOW, jobs=kw.get("jobs", []))))
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def job(n, state, exit_code=None, ended=NOW / 1000):
    return {"id": f"j{n}", "state": state, "exit_code": exit_code, "result": {"ended_at": ended} if state == "finished" else None}


def test_m_wall_is_served_and_registers():
    check_module_is_served_and_registers("wall")


def test_counts_running_finished_and_failed_today_from_the_loaded_jobs():
    day = 86400
    jobs = [job(1, "running"), job(2, "running"), job(3, "finished", 0), job(4, "finished", 1), job(5, "finished", 0, NOW / 1000 - 3 * day),
            {"id": "x", "state": "stale"}, {"id": "y"}]
    res = run_driver(jobs=jobs)
    assert res["count"] == {"running": 2, "finished": 1, "failed": 1, "loaded": 7}
    assert "loaded in this window only" in res["panel"] and "Failed today" in res["panel"]


def test_it_draws_inside_the_room_and_has_keyboard_regions():
    res = run_driver(flags={"still": "1"})
    assert [r["id"] for r in res["regions"]] == ["toggle", "clock", "calendar", "banner"]
    assert all(r["label"] for r in res["regions"])
    assert "10:08" in res["drawn"] and "DEC 2026" in res["drawn"] and "8" in res["drawn"] and "TUESDAY" in res["drawn"]
    assert res["inside"] is True


def test_pref_off_keeps_only_the_toggle_and_empty_or_odd_data_does_not_break():
    res = run_driver(prefs={"wall": False}, jobs=[{}, {"state": "finished"}])
    assert [r["id"] for r in res["regions"]] == ["toggle"] and "wall hidden" in res["drawn"]
    assert res["count"]["running"] == 0
