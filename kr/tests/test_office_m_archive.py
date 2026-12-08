"""kr office module "archive": the file is served and registers; the grouping and the drawing run against a fake api in node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-archive.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = []; const regions = []; const drawn = []; const rects = []; const res = { opened: [] };
global.krOffice = { register: m => { mods.push(m); return true; } };
global.window = {}; global.document = { hidden: false, getElementById: () => null };
eval(require('fs').readFileSync(0, 'utf8'));
const input = JSON.parse(process.env.INPUT);
const ROOM = { x: 1208, y: 138, w: 184, h: 114 };
const api = {
  demo: { active: false }, theme: new Proxy({}, { get: () => '#fff' }), rooms: { get: () => ROOM }, css() {}, debug: () => false,
  jobs: () => input.jobs, archive: { total: () => input.total }, on() {}, openJob: id => res.opened.push(id),
  regions: { add: s => { const r = Object.assign({}, s, { remove() { regions.splice(regions.indexOf(r), 1); } }); regions.push(r); return r; } },
  camera: { zoomTo: () => null, reset() {} },
  panel: { open: o => { const box = { kids: [], appendChild(c) { this.kids.push(c); } }; o.build(box); res.panel = JSON.stringify(box); res.title = o.title; return { close() { res.closed = true; } }; } },
  el: (tag, p, kids) => ({ tag, p: p || {}, kids: kids || [], appendChild(c) { this.kids.push(c); } }),
  rect: (x, y, w, h) => { rects.push([x, y, w, h]); }, text: s => { drawn.push(s); },
};
mods[0].init(api);
mods[0].drawBehind(null, 0, api);
res.regions = regions.map(r => ({ id: r.id, label: r.label, x: r.x, y: r.y, w: r.w, h: r.h }));
res.drawn = drawn;
res.inside = rects.every(r => r[0] >= ROOM.x && r[1] >= ROOM.y && r[0] + r[2] <= ROOM.x + ROOM.w && r[1] + r[3] <= ROOM.y + ROOM.h);
res.groups = mods[0].group(input.jobs).map(g => [g.day, g.jobs.map(j => j.id), g.failed]);
res.status = [mods[0].status(3, 3), mods[0].status(3, 90)];
if (regions[0]) regions[0].onClick({});
console.log(JSON.stringify(res));
"""


def run_driver(**kw):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    env = dict(os.environ, INPUT=json.dumps(dict(kw, jobs=kw.get("jobs", []), total=kw.get("total", 0))))
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def job(day, n, state="finished", exit_code=0, summary="task"):
    return {"id": f"j{day.replace('-', '')}-{n:06d}-ab{n:02d}", "short": f"ab{n:02d}", "state": state, "exit_code": exit_code,
            "started_at": f"{day}T12:00:00", "summary": summary}


def test_m_archive_is_served_and_registers():
    check_module_is_served_and_registers("archive")


def test_jobs_are_filed_by_day_newest_first_and_running_jobs_stay_out():
    jobs = [job("2026-12-01", 1), job("2026-12-01", 2, exit_code=1), job("2026-11-30", 1, "stale", None), job("2026-12-02", 1, "running", None)]
    res = run_driver(jobs=jobs)
    assert [g[0] for g in res["groups"]] == ["2026-12-01", "2026-11-30"]
    assert res["groups"][0][1] == sorted(res["groups"][0][1], reverse=True) and res["groups"][0][2] == 1
    assert [r["id"] for r in res["regions"]] == ["box-2026-12-01", "box-2026-11-30"]
    assert all(r["label"] for r in res["regions"])


def test_the_limited_load_is_shown_and_the_day_panel_lists_jobs_as_text():
    res = run_driver(jobs=[job("2026-12-01", 1, summary="<img src=x onerror=alert(1)>")], total=90)
    assert res["status"] == ["3 jobs loaded", "3 of 90 jobs loaded"]
    assert "1 of 90 jobs loaded" in res["drawn"]
    assert "Archive: Dec 1 2026" == res["title"] and "<img" in res["panel"] and "load older jobs" in res["panel"]


def test_it_draws_inside_the_room_and_odd_data_does_not_break():
    res = run_driver(jobs=[job("2026-12-01", i) for i in range(1, 4)] + [{}, {"id": "x"}, {"id": 5, "state": "finished"}, None])
    assert res["inside"] is True and len(res["regions"]) == 1
    empty = run_driver(jobs=[])
    assert "no filed jobs yet" in empty["drawn"] and empty["regions"] == []


def test_more_days_than_shelf_places_keep_only_the_newest_boxes():
    jobs = [job(f"2026-11-{d:02d}", 1) for d in range(1, 29)]
    res = run_driver(jobs=jobs)
    assert len(res["regions"]) == 21 and res["regions"][0]["id"] == "box-2026-11-28"
    assert "+7 older days" in res["drawn"]
