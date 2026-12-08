"""kr office module "accountant": the stub is served and registers; the cost estimate is checked with node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-accountant.js").read_text(encoding="utf-8")


def test_m_accountant_is_served_and_registers():
    check_module_is_served_and_registers("accountant")


def run_node(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ("const seen = []; global.krOffice = { register: m => { seen.push(m); return true; } };"
              "global.window = {};"
              "eval(require('fs').readFileSync(0, 'utf8'));"
              "const mod = seen[0]; const out = (() => { " + body + " })(); console.log(JSON.stringify(out));")
    done = subprocess.run([node, "-e", script], input=SOURCE, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


JOBS = """[
  { id: 'a', short: 'aaaa', role: 'dev', batch: 'fan x', started_at: '2026-12-03T10:00:00Z', elapsed: 3600, result: null },
  { id: 'b', short: 'bbbb', role: 'qa', batch: 'fan x', started_at: '2026-12-03T10:30:00Z', elapsed: 3600, result: null },
  { id: 'c', short: 'cccc', role: 'dev', batch: null, started_at: '2026-12-03T14:00:00Z', elapsed: 600,
    result: { began_at: Date.parse('2026-12-03T14:00:00Z') / 1000, ended_at: Date.parse('2026-12-03T14:30:00Z') / 1000 } },
  { id: 'd', short: 'dddd', role: 'dev', batch: null, started_at: 'garbage', elapsed: 5, result: null },
  { id: 'e', short: 'eeee', role: 'dev', batch: null, started_at: '2026-12-03T15:00:00Z', elapsed: null, result: null }
]"""


def test_rates_are_one_overridable_block_and_bad_overrides_are_ignored():
    out = run_node("""
      const d = mod.pickRates(undefined);
      const o = mod.pickRates({ vcpuHour: 1, gbHour: 'x', vcpu: -1, gb: 4, currency: 'cad', source: 's' });
      return { d, o };""")
    assert out["d"]["vcpuHour"] == 0.1276 and out["d"]["gbHour"] == 0.0169 and out["d"]["vcpu"] == 2 and out["d"]["gb"] == 8
    assert "pricing" in out["d"]["source"] and "2026-12-08" in out["d"]["source"]
    assert (out["o"]["vcpuHour"], out["o"]["gbHour"], out["o"]["vcpu"], out["o"]["gb"]) == (1, 0.0169, 2, 4)
    assert out["o"]["currency"] == "CAD" and out["o"]["overridden"] is True


def test_estimate_prices_jobs_batches_and_merges_overlapping_time_for_today():
    out = run_node(f"""
      const rates = mod.pickRates({{ vcpuHour: 1, gbHour: 0, vcpu: 1, gb: 1 }});   // exactly 1 per hour
      const now = Date.parse('2026-12-03T16:00:00Z') / 1000;
      const e = mod.estimate({JOBS}, {{ sessions: [] }}, now, rates, {{}});
      return {{ rows: e.rows.map(r => [r.id, r.seconds, r.cost]), batches: e.batches, unknown: e.unknown, basis: e.basis,
        jobsToday: e.todayJobs, rate: e.rate }};""")
    rows = {r[0]: r for r in out["rows"]}
    assert rows["a"][1] == 3600 and rows["a"][2] == pytest.approx(1.0)
    assert rows["c"][1] == 1800 and rows["c"][2] == pytest.approx(0.5)  # result.json's clock wins over elapsed
    assert out["unknown"] == 2 and "d" not in rows and "e" not in rows
    assert out["batches"] == [{"name": "fan x", "jobs": 2, "seconds": 7200, "cost": pytest.approx(2.0)}]
    assert out["basis"] == "jobs"
    # a and b overlap by half an hour: 10:00-11:30 merged is 1.5 h, plus c 0.5 h (the day may split in another time zone)
    assert out["jobsToday"] <= 2.0 + 1e-9


def test_estimate_prices_sessions_by_age_and_ends_ended_ones_at_the_idle_timeout():
    out = run_node("""
      const rates = mod.pickRates({ vcpuHour: 1, gbHour: 0, vcpu: 1, gb: 1 });
      const now = 1000000;
      const info = { idle_timeout: 600, sessions: [
        { id: 'up', probably_alive: true, started: now - 7200, last_used: now - 10 },
        { id: 'gone', probably_alive: false, started: now - 20000, last_used: now - 19000 },
        { id: 'old', probably_alive: true, age_seconds: 100000 },
        { id: 'nodata', probably_alive: true } ] };
      const e = mod.estimate([], info, now, rates, {});
      return { s: e.sessions.map(s => [s.id, s.known, s.seconds, s.cost]), basis: e.basis };""")
    s = {r[0]: r for r in out["s"]}
    assert s["up"][2] == 7200 and s["up"][3] == pytest.approx(2.0)
    assert s["gone"][2] == 1000 + 600  # up until the last use plus the idle timeout
    assert s["old"][2] == 8 * 3600  # never more than the 8 hour cap
    assert s["nodata"][1] is False and s["nodata"][3] == 0
    assert out["basis"] == "sessions"


def test_estimate_with_no_data_is_empty_and_old_runtimes_without_result_fields_work():
    out = run_node("""
      const rates = mod.pickRates();
      const e = mod.estimate([{ id: 'x', short: 'xxxx', started_at: '2026-12-03T10:00:00Z', elapsed: 60 }], null, 1e9, rates, {});
      const n = mod.estimate(undefined, undefined, 1e9, rates, {});
      return { rows: e.rows.length, basis: e.basis, nbasis: n.basis, today: n.today, bars: n.bars.length };""")
    assert out == {"rows": 1, "basis": "jobs", "nbasis": "none", "today": 0, "bars": 12}


def test_the_module_reads_no_html_and_no_network():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "eval("):
        assert banned not in SOURCE, banned
    assert "api.prefs.get(NAME, true)" in SOURCE  # a pref toggle, on by default
