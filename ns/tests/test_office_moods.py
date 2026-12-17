"""Moods on faces (part of the module "events"): smile after passing tests, frown after repeated failures, a drop near the time limit."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC

SOURCE = STATIC.joinpath("m-events.js").read_text(encoding="utf-8")
DEMO = STATIC.joinpath("demo.js").read_text(encoding="utf-8")

HARNESS = """
const seen = []; global.nsOffice = { register: m => { seen.push(m); return true; } };
global.document = { hidden: false, location: {} }; global.location = { search: '' };
global.performance = { now: () => 1000 };
eval(require('fs').readFileSync(0, 'utf8'));
const mod = seen[0], handlers = {}, drawn = [];
let cur = [];   // the jobs of the last tick: every one of them sits at a desk
const api = { prefs: { get: (k, d) => d, set() {} }, demo: { active: false }, jobs: () => [], characters: () => cur.map(j => ({ id: j.id, home: { x: 100, y: 100 }, seated: true })), openJob() {}, reduced: () => false,
  on: (n, f) => { (handlers[n] = handlers[n] || []).push(f); }, regions: { add: () => ({ update() {}, remove() {} }) },
  theme: new Proxy({}, { get: (_, k) => '#' + String(k) }), rect: (x, y, w, h, c) => drawn.push([x, y, w, h, c]), text() {} };
mod.init(api);
const tick = jobs => { cur = jobs; handlers.tick.forEach(f => f({ jobs })); };
const job = (id, extra) => Object.assign({ id, role: 'dev', state: 'running', exit_code: null, activity: 'tool', tests: null, elapsed: 100, beat_age: 5, resume_of: null }, extra || {});
const draw = () => { drawn.length = 0; mod.drawFront({}, 0, api); return drawn.filter(r => r[0] < 786); };   // the switch lamp (x 788) is not a mood

const has = (rects, c) => rects.some(r => r[4] === c);
"""


def run_node(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = HARNESS + "const out = (() => { " + body + " })(); console.log(JSON.stringify(out));"
    done = subprocess.run([node, "-e", script], input=SOURCE, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_passing_tests_give_a_smile_and_failing_tests_do_not():
    out = run_node("""
      tick([job('a', { tests: { passed: 5, failed: 0 } })]);
      const smile = draw();
      tick([job('a', { tests: { passed: 5, failed: 1 } })]);
      const fail = draw();
      tick([job('a', { tests: { passed: 0, failed: 0 } })]);
      const none = draw();
      return { smile: smile.length, cheek: has(smile, '#e58f86'), fail: has(fail, '#e58f86'), none: none.length };""")
    assert out["smile"] == 4 and out["cheek"] is True and out["fail"] is False and out["none"] == 0


def test_a_failed_exit_code_is_never_happy():
    out = run_node("""
      tick([job('a', { state: 'finished', exit_code: 1, tests: { passed: 5, failed: 0 } })]);
      return draw().length;""")
    assert out == 0


def test_a_frown_needs_repeated_failures():
    out = run_node("""
      tick([job('a', { tests: { passed: 5, failed: 2 } })]);
      const once = draw().length;
      tick([job('a', { tests: { passed: 5, failed: 2 } })]);
      const same = draw().length;           // the same summary seen again is still one failure
      tick([job('a', { tests: { passed: 6, failed: 1 } })]);
      const twice = draw();
      tick([job('a', { tests: { passed: 7, failed: 0 } })]);   // fixed: the count starts over
      const fixed = draw();
      tick([job('a', { tests: { passed: 7, failed: 1 } })]);
      const again = draw().length;
      return { once, same, twice: twice.length, red: has(twice, '#bad'), fixed: has(fixed, '#bad'), again };""")
    assert out == {"once": 0, "same": 0, "twice": 6, "red": True, "fixed": False, "again": 0}


def test_a_resumed_job_with_failing_tests_frowns_at_once():
    out = run_node("""
      tick([job('a', { resume_of: 'x', tests: { passed: 5, failed: 2 } })]);
      return draw().length;""")
    assert out > 0


def test_a_stale_job_shows_no_mood():
    out = run_node("""
      tick([job('a', { state: 'stale', resume_of: 'x', tests: { passed: 5, failed: 2 } }), job('b', { state: 'stale', tests: { passed: 5, failed: 0 } })]);
      return draw().filter(r => r[4] === '#info' || r[4] === '#bad' || r[4] === '#e58f86').length;""")
    assert out == 0


def test_a_sweat_drop_appears_only_near_the_time_limit_while_running():
    out = run_node("""
      tick([job('a', { elapsed: 20000 })]);
      const early = has(draw(), '#info');
      tick([job('a', { elapsed: 25000 })]);
      const near = has(draw(), '#info');
      tick([job('a', { elapsed: 25000, state: 'finished', exit_code: 0 })]);
      const done = has(draw(), '#info');
      tick([job('a', { elapsed: 40000 })]);   // far past the limit: the job was stopped, not nervous
      const over = has(draw(), '#info');
      return { early, near, done, over };""")
    assert out == {"early": False, "near": True, "done": False, "over": False}


def test_moods_stop_when_the_switch_is_off_and_the_tab_is_hidden():
    out = run_node("""
      tick([job('a', { tests: { passed: 5, failed: 0 } })]);
      const shown = draw().length;
      document.hidden = true; const hidden = draw().length; document.hidden = false;
      api.prefs.get = () => false; const off = draw().length;
      return { shown, hidden, off };""")
    assert out["shown"] > 0 and out["hidden"] == 0 and out["off"] == 0


def test_moods_draw_only_rectangles_never_job_text():
    assert "api.text(" not in SOURCE.split("function drawSmile")[1].split("function drawSweat")[0]


def test_demo_has_a_job_for_each_mood():
    for needle in ("by('ff66').tests = { passed: 118, failed: 0 }", "by('d4f2').tests = { passed: 12, failed: 3 }", "by('55b7').elapsed = 25400"):
        assert needle in DEMO
