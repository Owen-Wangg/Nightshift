"""kr office module "bubble": the file is served and registers; the pure helpers and the drawing run in node."""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-bubble.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
const lib = (() => { const module = { exports: {} }; eval(require('fs').readFileSync(0, 'utf8')); return module.exports; })();
const input = JSON.parse(process.env.INPUT);
const mod = mods[0]; const drawn = []; const rects = []; const handlers = {}; let jobs = input.jobs;
const api = {
  theme: new Proxy({}, { get: () => '#fff' }), prefs: { get: (k, f) => (k in (input.prefs || {}) ? input.prefs[k] : f) },
  flag: n => (input.flags || {})[n] || '', now: () => input.now, jobs: () => jobs, desks: () => input.desks, reduced: () => !!input.reduced,
  on: (n, f) => { handlers[n] = f; }, rect: (x, y, w, h) => rects.push([x, y, w, h]), text: (s, x, y) => drawn.push([s, x, y]),
};
mod.init(api);
const ctx = { globalAlpha: 1 };
mod.drawFront(ctx, 0, api);
const first = drawn.map(d => d[0]); drawn.length = 0;
if (input.after) { jobs = input.after; handlers.tick({}); mod.drawFront(ctx, 0, api); }
console.log(JSON.stringify({ first, second: drawn.map(d => d[0]), rects, helpers: input.helpers ? {
  clean: lib.clean(input.helpers.clean), clip: lib.clip(input.helpers.clip, 10), w: lib.window3(7, 7000, false), w0: lib.window3(7, 7000, true), w2: lib.window3(2, 5, false) } : null }));
"""


def desk(pool="dev", x=58, y=222, job=None, w=40):
    return {"pool": pool, "x": x, "y": y, "w": w, "job": job}


def job(n, line, state="running"):
    return {"id": f"j{n}", "state": state, "last_line": line}


def run(jobs, desks, **extra):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    import os

    env = dict(os.environ, INPUT=json.dumps({"jobs": jobs, "desks": desks, "now": 1000, **extra}))
    done = subprocess.run(
        [node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_served_and_registers():
    check_module_is_served_and_registers("bubble")


def test_helpers_clean_clip_and_rotate():
    res = run([], [], helpers={"clean": "[tool] Read\x1b[31m  a\tb\u202e\n", "clip": "abcdefghijklmnop"})
    h = res["helpers"]
    assert h["clean"] == "> Read [31m a b"
    assert h["clip"] == "abcdefg..." and len(h["clip"]) == 10
    assert h["w"] == [3, 4, 5]  # 7000 ms is the second window
    assert h["w0"] == [0, 1, 2]  # #still=1 never rotates
    assert h["w2"] == [0, 1]


def test_only_running_seated_jobs_get_a_bubble_and_text_is_clipped():
    desks = [desk(job="j1"), desk(x=160, job="j2"), desk(x=262, job="j3"), desk("qa", 546, 122, "j4", 54)]
    jobs = [job(1, "[tool] Read src/app.py"), job(2, "x" * 300), job(3, "done", "finished"), job(4, "qa line")]
    res = run(jobs, desks)
    assert res["first"][0] == "> Read src/app.py"
    assert len(res["first"]) == 2  # the finished job and the qa desk get none
    assert res["first"][1].endswith("...") and len(res["first"][1]) < 30


def test_at_most_three_at_once_and_they_rotate():
    desks = [desk(x=58 + 102 * i, job=f"j{i}") for i in range(5)]
    jobs = [job(i, f"line {i}") for i in range(5)]
    a = run(jobs, desks, now=0)
    b = run(jobs, desks, now=7000)
    c = run(jobs, desks, now=7000, flags={"still": "1"})
    assert a["first"] == ["line 0", "line 1", "line 2"]
    assert b["first"] == ["line 3", "line 4", "line 0"]
    assert c["first"] == ["line 0", "line 1", "line 2"]


def test_it_follows_the_log_and_hides_when_the_job_ends_or_the_pref_is_off():
    desks = [desk(job="j1")]
    res = run([job(1, "first")], desks, after=[job(1, "second")])
    assert res["first"] == ["first"] and res["second"] == ["second"]
    assert run([job(1, "first")], desks, after=[job(1, "first", "finished")])["second"] == []
    assert run([job(1, "first")], desks, prefs={"bubble": False})["first"] == []


def test_bubbles_stay_in_the_gap_between_desks():
    desks = [desk(x=58 + 102 * i, job=f"j{i}") for i in range(5)] + [desk("research", 744, 248, "j9", 46)]
    jobs = [job(i, "y" * 200) for i in range(5)] + [job(9, "z" * 200)]
    res = run(jobs, desks, now=0)
    assert res["first"] and all(len(t) < 40 for t in res["first"])
    assert res["rects"] and max(x + w for x, _y, w, _h in res["rects"]) <= 800
    for x, _y, w, _h in res["rects"]:
        assert 0 <= x and x + w <= 800


def test_odd_data_does_not_throw():
    res = run(
        [{}, {"id": "j1", "state": "running", "last_line": None}, {"id": "j2", "state": "running", "last_line": 5}],
        [desk(job="j2"), desk(job=None, x=160)],
    )
    assert res["first"] == ["5"]
