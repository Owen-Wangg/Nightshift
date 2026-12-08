"""kr office module "guardwall": the stub is served and registers; the module runs against a fake api in node."""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources

import pytest
from office_mod_helper import check_module_is_served_and_registers

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-guardwall.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = []; const regions = []; const drawn = []; const handlers = {}; const opened = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
global.window = {}; global.document = { hidden: false };
eval(process.argv[1] ? require('fs').readFileSync(0, 'utf8') : '');
const jobs = JSON.parse(process.env.JOBS);
const api = {
  demo: { active: false }, theme: new Proxy({}, { get: () => '#fff' }), prefs: { get: (k, f) => f },
  rooms: { get: () => ({ x: 1004, y: 356, w: 188, h: 116 }) }, css() {}, debug: () => false,
  jobs: () => jobs, job: id => jobs.find(j => j.id === id) || null, openJob() {},
  on: (n, f) => { handlers[n] = f; },
  regions: { add: s => { regions.push(s); return { remove() { regions.splice(regions.indexOf(s), 1); } }; } },
  panel: { open: o => { opened.push(o); return { close() {} }; } },
  el: (tag, p, kids) => ({ tag, p: p || {}, kids: kids || [], appendChild(c) { this.kids.push(c); } }),
  rect() {}, text: (s) => { drawn.push(s); },
};
mods[0].init(api);
mods[0].drawBehind(null, 0, api);
const walk = (n, out) => { if (n && n.p && n.p.text) out.push(n.p.text); if (n && n.kids) n.kids.forEach(k => walk(k, out)); return out; };
const res = { regions: regions.map(r => ({ id: r.id, label: r.label })), drawn };
if (regions.length > 1) { regions[1].onClick({}); const box = { kids: [], appendChild(c) { this.kids.push(c); } }; opened[0].build(box); res.panel = walk(box, []); res.title = opened[0].title; }
console.log(JSON.stringify(res));
"""


def run_driver(jobs):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    import os

    env = dict(os.environ, JOBS=json.dumps(jobs))
    done = subprocess.run([node, "-e", DRIVER, "x"], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def job(n, guard=None, last=None):
    result = {"counts": {"guard": guard}} if guard is not None else None
    return {"id": f"j{n}", "short": f"s{n}", "summary": f"task {n}", "result": result, "blocked_last": last}


def test_m_guardwall_is_served_and_registers():
    check_module_is_served_and_registers("guardwall")


def test_the_most_frequent_message_comes_first_and_jobs_are_merged():
    jobs = [job(1, [{"msg": "eval is not allowed", "hint": "no eval", "count": 2}]),
            job(2, [{"msg": "Eval is not allowed", "hint": "", "count": 1}, {"msg": "force push", "hint": "", "count": 1}]),
            job(3, None, "force push")]
    res = run_driver(jobs)
    assert [r["id"] for r in res["regions"]] == ["board", "note-0", "note-1"]
    assert "x3" in res["drawn"] and "x2" in res["drawn"]
    assert res["panel"][0] == "eval is not allowed" and "Hint: no eval" in res["panel"]
    assert "Blocked 3 times in 2 jobs." in res["panel"]
    assert all(r["label"] for r in res["regions"])


def test_secrets_are_hidden_and_long_text_is_cut():
    secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"
    jobs = [job(1, [{"msg": f"git push https://x:{secret}@host password=hunter2 " + "z" * 400, "hint": "token: abcdef", "count": 1}])]
    res = run_driver(jobs)
    text = " ".join(res["panel"])
    assert secret not in text and "hunter2" not in text and "abcdef" not in text
    assert "[hidden]" in text
    assert max(len(t) for t in res["panel"]) <= 220


def test_no_blocks_draws_the_empty_wall_with_only_the_board_region():
    res = run_driver([job(1, []), job(2, None, None)])
    assert [r["id"] for r in res["regions"]] == ["board"]
    assert "nothing blocked yet" in res["drawn"]


def test_old_data_without_result_or_counts_does_not_break():
    res = run_driver([{"id": "a", "short": "a"}, {"id": "b", "short": "b", "result": {"status": "clean"}}])
    assert [r["id"] for r in res["regions"]] == ["board"]
