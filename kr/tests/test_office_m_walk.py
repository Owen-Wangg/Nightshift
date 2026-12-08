"""kr office module "walk": the file is served and registers; the kinds, the routes and the errand loop run against a fake api in node."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import resources
from itertools import pairwise

import pytest
from office_mod_helper import check_module_is_served_and_registers

from kiro_remote import office

SOURCE = resources.files("kiro_remote").joinpath("office_static", "m-walk.js").read_text(encoding="utf-8")

DRIVER = r"""
const mods = [];
global.krOffice = { register: m => { mods.push(m); return true; } };
eval(require('fs').readFileSync(0, 'utf8'));
const input = JSON.parse(process.env.INPUT);
const m = mods[0];
const res = {};
if (input.kinds) res.kinds = input.kinds.map(j => m.kindOf(j));
if (input.plans) res.plans = input.plans.map(p => m.plan(p[0], p[1], p[2], p[3], p[4]));
if (input.run) {
  let now = 1000, handlers = {};
  const chars = input.run.chars.map(c => Object.assign({ walking: false, away: false, leaving: false }, c, { seatX: c.x, seatY: c.y }));
  const moves = [], homes = [];
  const api = {
    prefs: { get: (k, f) => f }, reduced: () => !!input.run.reduced, flag: n => (input.run.flags || {})[n] || '', now: () => now,
    jobs: () => input.run.jobs, desks: () => input.run.desks,
    on: (n, f) => { handlers[n] = f; },
    chars: {
      list: () => chars.map(c => Object.assign({}, c)),
      move: (id, x, y) => { const c = chars.find(k => k.id === id); if (!c || c.leaving) return false; c.away = true; c.tx = x; c.ty = y; moves.push([id, x, y]); return true; },
      home: id => { homes.push(id); const c = chars.find(k => k.id === id); c.tx = c.seatX; c.ty = c.seatY; return true; },
    },
    rect() {}, theme: new Proxy({}, { get: () => '#fff' }), debug: () => false,
  };
  m.init(api);
  const arrive = () => chars.forEach(c => { if (c.tx !== undefined) { c.x = c.tx; c.y = c.ty; if (c.tx === c.seatX && c.ty === c.seatY) c.away = false; } });
  handlers.tick({});
  const peak = [];
  for (let i = 0; i < 400; i++) {
    m.drawBehind(null, 0, api);
    peak.push(m.state().walkers.length);
    arrive();
    now += 500;
  }
  res.moves = moves; res.homes = homes; res.peak = Math.max.apply(null, peak); res.state = m.state(); res.at = chars.map(c => [c.id, c.x, c.y, c.away]);
}
console.log(JSON.stringify(res));
"""

# the walls of the office (office.js, paintBackground: the dividers and the outer walls) as [x, y, w, h]
WALLS = [[168, 40, 4, 90], [168, 160, 4, 20], [478, 40, 4, 60], [478, 132, 4, 48], [586, 180, 4, 70], [586, 282, 4, 108],
         [590, 282, 80, 4], [700, 282, 100, 4], [796, 0, 4, 214], [796, 238, 4, 152], [0, 0, 4, 390], [0, 386, 536, 4]]
POOLS = {"ceo": [(88, 118)], "board": [(214 + i * 38, 106) for i in range(7)],
         "dev": [(x, y) for y in (222, 267, 312) for x in (58, 160, 262, 364, 466)], "hot": [(x, 357) for x in (58, 160, 262, 364, 466)],
         "qa": [(546, 122), (628, 122), (710, 122)], "research": [(650, 248), (744, 248)], "ops": [(650, 362), (744, 362)]}
WIDTH = {"ceo": 70, "board": 38, "dev": 40, "hot": 36, "qa": 54, "research": 46, "ops": 48}


def run_driver(**kw):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    env = dict(os.environ, INPUT=json.dumps(kw))
    done = subprocess.run([node, "-e", DRIVER], input=SOURCE, env=env, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_m_walk_is_served_and_registers():
    check_module_is_served_and_registers("walk")


def test_m_walk_uses_only_numbers_and_patterns():
    assert "innerHTML" not in SOURCE and "textContent" not in SOURCE and "eval(" not in SOURCE
    assert "localStorage" not in SOURCE and "fetch(" not in SOURCE


def job(state="running", tool=None, **kw):
    return dict({"id": "j1", "state": state, "exit_code": None, "activity": "tool", "last_tool": tool, "last_line": ""}, **kw)


def test_kinds_from_state_exit_code_and_the_last_tool_line():
    jobs = [
        job(tool="[tool] Running: uv run pytest -q"), job(tool="[tool] Running: npm test"), job(tool="[tool] Running: go test ./..."),
        job(tool="[tool] Running: git push origin agent/x"), job(tool="[tool] Web search: queue libraries"),
        job(tool="[tool] Running: grep -rn foo ."), job(tool="[tool] Read src/app.py"), job(tool=None),
        job(activity="blocked", tool="[tool] Read a"), job("finished", exit_code=6, activity="failed"),
        job("finished", exit_code=0, tool="[tool] Running: git push"), job("stale", tool="[tool] Running: pytest"),
        job(tool=None, last_line="[tool] Running: pytest tests/"), job(tool=None, last_line="I will run pytest now"),
        job(tool=123), {"id": "x"}, None,
    ]
    got = run_driver(kinds=jobs)["kinds"]
    assert got == ["test", "test", "test", "push", "research", "research", "", "", "guard", "guard", "", "", "test", "", "", "", ""]


def inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def crosses(rect, a, b):
    """Whether the straight walk a -> b (axis-parallel or diagonal) touches the rectangle (sampled every pixel)."""
    n = int(max(abs(b[0] - a[0]), abs(b[1] - a[1]))) + 1
    return any(inside(rect, a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1))


ROOMS = ["qa", "library", "mail", "guard"]


def all_plans():
    reqs = [(pool, x, y, room, k) for pool, seats in POOLS.items() for x, y in seats for room in ROOMS for k in range(3)]
    return reqs, run_driver(plans=[list(r) for r in reqs])["plans"]


def test_every_route_exists_stays_in_the_world_and_never_crosses_a_wall():
    reqs, plans = all_plans()
    for req, route in zip(reqs, plans, strict=True):
        assert route, req
        pts = [(req[1], req[2])] + [tuple(p) for p in route]
        for a, b in pairwise(pts):
            assert 0 <= b[0] <= 1200 and 0 <= b[1] <= 390, (req, b)
            for wall in WALLS:
                assert not crosses(wall, a, b), (req, a, b, wall)


def test_routes_do_not_walk_through_the_desks_of_others():
    reqs, plans = all_plans()
    for req, route in zip(reqs, plans, strict=True):
        pts = [(req[1], req[2])] + [tuple(p) for p in route]
        for a, b in list(pairwise(pts))[1:]:   # the first leg leaves the own seat
            for pool, seats in POOLS.items():
                for x, y in seats:
                    if (x, y) == (req[1], req[2]):
                        continue
                    w = WIDTH[pool]
                    body = [x - w / 2 + 1, y - 3, w - 2, 12]
                    assert not crosses(body, a, b), (req, a, b, pool, x, y)


def test_stops_are_where_the_rooms_are_and_walkers_of_one_room_stand_apart():
    reqs, plans = all_plans()
    ends = {}
    for req, route in zip(reqs, plans, strict=True):
        ends.setdefault((req[3], req[4]), set()).add(tuple(route[-1]))
    for (room, _k), stops in ends.items():
        assert len(stops) == 1, (room, stops)
        (x, y), = stops
        if room == "qa":
            assert 480 <= x < 586 and 160 <= y <= 180
        elif room == "library":
            assert 673 <= x <= 721 and y == 226
        elif room == "mail":
            assert 1048 <= x <= 1192 and y == 250
        else:
            assert 1004 <= x <= 1192 and y == 259
    for room in ROOMS:
        assert len({next(iter(ends[(room, k)])) for k in range(3)}) == 3


def office_run(jobs, chars, desks, **kw):
    return run_driver(run=dict(jobs=jobs, chars=chars, desks=desks, **kw))


DESKS = [{"pool": "dev", "x": 58 + 102 * i, "y": 222} for i in range(5)] + [{"pool": "research", "x": 650, "y": 248}]


def test_errand_loop_walks_out_waits_and_goes_home_with_three_walkers_at_most():
    jobs = [job(id=f"d{i}", tool="[tool] Running: pytest") for i in range(5)]
    chars = [{"id": f"d{i}", "x": 58 + 102 * i, "y": 222} for i in range(5)]
    out = office_run(jobs, chars, DESKS)
    assert out["peak"] == 3  # the other two wait for a free place
    done = {h for h in out["homes"]}
    assert done == {f"d{i}" for i in range(5)}  # everybody went and came back (each job only once: the cooldown and the key)
    assert len(out["homes"]) == 5
    assert out["state"]["walkers"] == [] and out["state"]["queue"] == []
    assert all(not away for _id, _x, _y, away in out["at"])  # every character sits at its desk again
    first = [m for m in out["moves"] if m[0] == "d0"]
    assert first[0][1:] != [58, 222] and first[-1][1:] == first[0][1:]  # out along the route, back by the same points


def test_nobody_walks_with_reduced_motion_or_still_or_without_a_seat():
    jobs = [job(id="d0", tool="[tool] Running: pytest")]
    chars = [{"id": "d0", "x": 58, "y": 222}]
    assert office_run(jobs, chars, DESKS, reduced=True)["moves"] == []
    assert office_run(jobs, chars, DESKS, flags={"still": "1"})["moves"] == []
    assert office_run(jobs, chars, [])["moves"] == []  # a character without a desk (the lobby) stays
    assert office_run(jobs, [dict(chars[0], leaving=True)], DESKS)["moves"] == []


def test_classify_and_the_job_dict_carry_the_last_tool_line():
    info = office.classify(["hello", "[tool] Running: pytest -q", "[tool] status ok", "done"])
    assert info["last_tool"] == "Running: pytest -q"  # the [tool] prefix is stripped (shared with m-hover.js)
    assert office.classify(["thinking"])["last_tool"] is None
    assert office.classify(["[tool] " + "x" * 400])["last_tool"] == ("x" * 400)[: office.TOOL_CHARS]
    assert office._stub_job("j20261203-221200-aaaa")["last_tool"] is None
