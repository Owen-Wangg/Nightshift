"""kr office module "report": served and registered, and its pure parts (day filter, cost, text, Markdown) run in Node."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-report.js").read_text(encoding="utf-8")

DAY = "2026-12-03T"


def job(short, state="finished", exit_code=0, hour="10", **extra):
    base = {"id": "j-" + short, "short": short, "role": "dev", "repo": "acme/shop", "summary": "Do " + short, "state": state,
            "exit_code": exit_code, "activity": "done", "started_at": f"{DAY}{hour}:00:00", "elapsed": 600}
    base.update(extra)
    return base


def node_run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = (
        "let def; global.krOffice = { register: m => { def = m; return true; } };"
        "eval(require('fs').readFileSync(0, 'utf8'));"
        f"const T = def.testing; console.log(JSON.stringify((() => {{ {body} }})()));"
    )
    done = subprocess.run([node, "-e", script], input=SOURCE, check=False, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def report(jobs, over="null"):
    return node_run(f"const r = T.build({json.dumps(jobs)}, new Date(2026, 11, 3, 15).getTime(), {over});"
                    "return { r, text: T.toText(r), md: T.toMarkdown(r) };")


def test_m_report_is_served_and_registers():
    check_module_is_served_and_registers("report")


def test_source_never_builds_html_or_reaches_the_network_or_runs_anything():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "http://", "https://", "eval(", "/api/"):
        assert bad not in SOURCE


def test_counts_failures_with_reasons_branches_and_batches():
    jobs = [
        job("aaaa", branch="agent/x", links={"pr": "https://h/acme/shop/pull/41"}),
        job("bbbb", exit_code=1, error_line="error: lint failed", batch="fan 1"),
        job("cccc", exit_code=143),
        job("dddd", exit_code=5, blocked_last="git push --force", batch="fan 1"),
        job("eeee", state="running", exit_code=None, activity="tool", batch="flow rel"),
        job("ffff", state="running", exit_code=None, activity="blocked"),
        job("gggg", state="stale", exit_code=None),
        job("old1", hour="10", started_at="2026-12-02T10:00:00"),
    ]
    out = report(jobs)
    r = out["r"]
    assert (r["day"], r["total"]) == ("2026-12-03", 7)
    assert [len(r[k]) for k in ("done", "failed", "running", "blocked", "stale")] == [1, 3, 1, 1, 1]
    assert [x["reason"] for x in r["failed"]] == ["error: lint failed", "stopped (exit code 143)", "blocked: git push --force"]
    assert r["branches"] == [{"name": "agent/x", "repo": "acme/shop", "pr": "41"}]
    assert {b["name"]: (b["jobs"], b["failed"], b["open"]) for b in r["batches"]} == {"fan 1": (2, 2, 0), "flow rel": (1, 0, 1)}
    text = out["text"]
    assert text.startswith("kr daily report 2026-12-03\n\nJobs: 7 (1 done, 3 failed, 1 running, 1 blocked, 1 stale)")
    assert "bbbb (dev, acme/shop): Do bbbb [error: lint failed]" in text
    assert "agent/x (acme/shop) PR #41" in text and "fan 1: 2 jobs, 0 done, 2 failed, 0 open" in text
    assert "old1" not in text
    assert out["md"].startswith("# kr daily report 2026-12-03") and "## Failed (3)" in out["md"]


def test_empty_day_says_none():
    out = report([])
    assert "Jobs: 0 (none)" in out["text"] and "Estimated cost: ~$0.00" in out["text"] and "  none" in out["text"]
    assert "_none_" in out["md"]


def test_cost_merges_overlapping_jobs_and_uses_the_accountant_rate():
    jobs = [job("aaaa", hour="10"), job("bbbb", hour="10", started_at=DAY + "10:05:00")]   # 10:00-10:10 and 10:05-10:15
    cost = report(jobs)["r"]["cost"]
    per_second = (2 * 0.1276 + 8 * 0.0169) / 3600
    assert cost == pytest.approx(900 * per_second)
    over = report(jobs, "{ vcpuHour: 1, gbHour: 0, vcpu: 1, gb: 1, currency: 'eur' }")
    assert over["r"]["currency"] == "EUR" and over["r"]["cost"] == pytest.approx(900 / 3600)
    assert "Estimated cost: ~EUR 0.250 (estimate" in over["text"]


def test_untrusted_text_is_one_line_defused_and_escaped():
    evil = "line1\nline2 \x1b[31m @channel @here [x](http://e) `tick` *b* <b> #h \u202e"
    jobs = [job("aaaa", exit_code=1, summary=evil, error_line=evil, branch="a`b\nc")]
    out = report(jobs)
    for form in (out["text"], out["md"]):
        assert "\x1b" not in form and "\u202e" not in form and "@channel" not in form and "@here" not in form
    assert "@\u200bchannel" in out["text"]
    md = out["md"]
    assert "\\[x\\]" in md and "\\*b\\*" in md and "\\<b\\>" in md and "\\#h" in md and "line1 line2" in md
    assert len(out["text"].splitlines()) == len(set(out["text"].splitlines())) + out["text"].splitlines().count("")   # no injected extra lines


def test_long_lists_are_cut():
    jobs = [job(f"j{i:03d}", hour="09") for i in range(40)]
    text = report(jobs)["text"]
    assert "Done (40)" in text and "... and 15 more" in text and "j024" in text and "j025" not in text
