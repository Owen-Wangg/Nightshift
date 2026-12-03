"""kr office module "blueprint": the flow data kr flow writes into job specs, how read_job exposes it, and the
module's model (flows, columns, edges) run in Node. The browser checks are in test_office_browser_m_blueprint.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock  # noqa: F401  (used by the imported ctx fixture)

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers
from test_flow import EXEC_REPO, REPO, FakeRemote, ctx  # noqa: F401  (ctx is a fixture)
from test_office import BUCKET, DEV, J1, StubS3, finished_job

from kiro_remote import commands as c
from kiro_remote import flow as f
from kiro_remote import office


def test_m_blueprint_is_served_and_registers():
    check_module_is_served_and_registers("blueprint")


# ------------------------------------------------------------------ kr flow writes the structure


def test_request_round_reads_the_fix_round_from_the_key():
    assert f.request_round(f.JobRequest("fix:api:2", "fix")) == 2
    assert f.request_round(f.JobRequest("test:api:1r1", "test")) == 1
    assert f.request_round(f.JobRequest("plan:-:0", "plan")) == 0
    assert f.request_round(f.JobRequest("odd", "work")) == 0


def test_step_dependencies_follow_the_flow_order():
    latest = {("plan", None): "j1", ("work", "a"): "j2", ("work", "b"): "j3", ("test", "a"): "j4", ("test", "b"): "j5",
              ("review", None): "j6", ("integrate", None): "j7"}
    assert f.step_dependencies("plan", None, latest) == []
    assert f.step_dependencies("work", "a", latest) == ["j1"]
    assert f.step_dependencies("test", "a", {("work", "a"): "j2"}) == ["j2"]
    assert f.step_dependencies("test", "a", {("work", "a"): "j2", ("fix", "a"): "j9"}) == ["j9"]
    assert f.step_dependencies("fix", "a", latest) == ["j4", "j6"]
    assert f.step_dependencies("review", None, latest) == ["j4", "j5"]
    assert f.step_dependencies("integrate", None, latest) == ["j6"]
    assert f.step_dependencies("final-test", None, latest) == ["j7"]
    assert f.step_dependencies("work", "a", {}) == []


def test_runtime_starter_writes_flow_structure_only_for_a_flow(ctx, monkeypatch):  # noqa: F811
    specs: list[dict] = []
    ids = iter(f"j20261203-2200{n:02d}-aaaa" for n in range(20))
    monkeypatch.setattr(c, "new_job_id", lambda: next(ids))
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: specs.extend(s for _, s in jobs) or [{"job": j, "ok": True} for j, _ in jobs])
    monkeypatch.setattr(c, "_import_changes", lambda *a: None)
    monkeypatch.setattr(c, "_start_recorded", lambda ctx_, remote, job_id, mode, slug, summary, spec: specs.append(spec))
    starter = f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO, batch="flow demo", flow="demo")
    out = starter.start([f.JobRequest("plan:-:0", "plan", role="ceo", prompt="plan")])
    out |= starter.start([f.JobRequest("work:a:0", "work", task="a", role="dev", prompt="do a")])
    out |= starter.start([f.JobRequest("test:a:0", "test", task="a", command="npm test")])
    assert [(s["step"], s["task"], s["round"]) for s in specs] == [("plan", None, 0), ("work", "a", 0), ("test", "a", 0)]
    assert specs[0]["flow"] == "demo" and specs[0]["depends_on"] == []
    assert specs[1]["depends_on"] == [out["plan:-:0"].job_id] and specs[2]["depends_on"] == [out["work:a:0"].job_id]
    specs.clear()
    f.RuntimeStarter(ctx, FakeRemote(), REPO, Path("."), EXEC_REPO).start([f.JobRequest("w", "work", prompt="x")])
    assert "flow" not in specs[0] and "depends_on" not in specs[0]


# ------------------------------------------------------------------ read_job exposes it, and tolerates anything else


def read(spec):
    s3 = StubS3()
    finished_job(s3, J1, "0", spec={"mode": "run", "prompt": "Fix it", "repo": {"slug": "o/r"}, **spec})
    return office.read_job(s3, BUCKET, f"agents/users/{DEV}/jobs/{J1}/", 1_800_000_000)


def test_read_job_exposes_the_flow_fields():
    job = read({"flow": "orders", "step": "fix", "task": "api", "round": 2, "depends_on": ["j20261203-225000-1234"]})
    assert (job["flow"], job["step"], job["task"], job["round"], job["depends_on"]) == ("orders", "fix", "api", 2, ["j20261203-225000-1234"])


def test_read_job_of_an_old_job_has_empty_flow_fields():
    job = read({})
    assert (job["flow"], job["step"], job["task"], job["round"], job["depends_on"]) == (None, None, None, 0, [])


@pytest.mark.parametrize("spec", [
    {"flow": "Bad Name", "step": "work"}, {"flow": "ok", "step": "hack"}, {"flow": 3, "step": "work"}, {"flow": "ok"},
    {"flow": ["x"], "step": ["work"]}, {"flow": "ok", "step": {"a": 1}}])
def test_read_job_drops_flow_data_that_does_not_fit(spec):
    job = read(spec)
    assert job["flow"] is None and job["step"] is None and job["depends_on"] == []


def test_read_job_cleans_the_odd_parts_of_flow_data():
    job = read({"flow": "ok", "step": "test", "task": "<b>x</b>", "round": True,
                "depends_on": ["j20261203-225000-1234", "../../etc", 5, None] + ["j20261203-225000-1234"] * 30})
    assert job["task"] is None and job["round"] == 0 and len(job["depends_on"]) <= 20
    assert all(d == "j20261203-225000-1234" for d in job["depends_on"])
    assert read({"flow": "ok", "step": "test", "round": 5000})["round"] == 0
    assert read({"flow": "ok", "step": "test", "depends_on": "j20261203-225000-1234"})["depends_on"] == []


# ------------------------------------------------------------------ the module's model, run in Node

NODE = r"""
const seen = []; global.krOffice = { register: m => { seen.push(m); return true; } };
eval(require('fs').readFileSync(process.argv[1], 'utf8'));
const jobs = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const flows = seen[0].buildFlows(jobs);
const strip = n => ({ id: n.id, task: n.task, state: n.state, ghost: n.ghost });
console.log(JSON.stringify(flows.map(f => ({ name: f.name, structured: f.structured, state: f.state, count: f.count,
  columns: f.columns.map(c => ({ key: c.key, ghost: c.ghost, nodes: c.nodes.map(strip) })),
  edges: f.edges.map(e => [e[0].id, e[1].id]) }))));
"""


def model(jobs):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = STATIC.joinpath("m-blueprint.js")
    done = subprocess.run([node, "-e", NODE, str(path)], input=json.dumps(jobs), check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def job(short, **kw):
    base = {"id": "j-" + short, "short": short, "role": "dev", "mode": "run", "state": "finished", "exit_code": 0, "activity": "done",
            "started_at": "2026-12-03T22:10:00Z", "batch": None, "flow": None, "step": None, "task": None, "round": 0, "depends_on": []}
    base.update(kw)
    return base


def flow_job(short, step, task, rnd=0, deps=(), **kw):
    return job(short, flow="orders", step=step, task=task, round=rnd, depends_on=list(deps), **kw)


def test_model_draws_a_flow_in_order_with_dependencies_and_pending_steps():
    jobs = [flow_job("p", "plan", None), flow_job("wa", "work", "a", deps=["j-p"]), flow_job("wb", "work", "b", deps=["j-p"]),
            flow_job("ta", "test", "a", deps=["j-wa"]), flow_job("tb", "test", "b", deps=["j-wb"], exit_code=1, activity="failed"),
            flow_job("fb", "fix", "b", 1, deps=["j-tb"], state="running", exit_code=None, activity="tool")]
    (flow,) = model(jobs)
    assert flow["structured"] and flow["state"] == "running" and flow["count"] == 6
    assert [c["key"] for c in flow["columns"]] == ["plan:0", "work:0", "test:0", "fix:1", "test:1", "review:1", "integrate:0", "final-test:0"]
    assert [c["ghost"] for c in flow["columns"]] == [False] * 4 + [True] * 4
    assert [(n["task"], n["state"]) for n in flow["columns"][2]["nodes"]] == [("a", "done"), ("b", "failed")]
    assert ["j-p", "j-wa"] in flow["edges"] and ["j-tb", "j-fb"] in flow["edges"]
    assert ["j-ta", "j-tb"] not in flow["edges"]


def test_model_orders_fix_test_review_rounds_and_falls_back_to_the_step_before():
    jobs = [flow_job("wa", "work", "a"), flow_job("ta", "test", "a", exit_code=1, activity="failed"), flow_job("fa", "fix", "a", 1),
            flow_job("ta2", "test", "a", 1), flow_job("r", "review", None, 1)]   # none of these has depends_on
    (flow,) = model(jobs)
    assert [c["key"] for c in flow["columns"]][:5] == ["work:0", "test:0", "fix:1", "test:1", "review:1"]
    assert [["j-wa", "j-ta"], ["j-ta", "j-fa"], ["j-fa", "j-ta2"], ["j-ta2", "j-r"]] == [e for e in flow["edges"] if e[1] != "ghost"][:4]


def test_model_groups_old_jobs_by_batch_and_role_and_ignores_loners():
    jobs = [job("a", role="ceo", batch="flow old"), job("b", role="dev", batch="flow old"), job("c", role="dev", batch="flow old"),
            job("d", role="board", batch="flow old", state="running", exit_code=None, activity="tool"),
            job("e", role="dev", mode="resume", batch="flow old"), job("x", batch="alone"), job("y")]
    (flow,) = model(jobs)
    assert flow["name"] == "flow old" and not flow["structured"] and flow["count"] == 5 and flow["state"] == "running"
    assert [c["key"] for c in flow["columns"]] == ["plan:0", "work:0", "review:0", "fix:1"]
    assert not any(c["ghost"] for c in flow["columns"])


def test_model_survives_empty_and_odd_input():
    assert model([]) == []
    assert model([job("z", flow="x", step="work", depends_on=["nope", "j-z"])])[0]["edges"] == [["j-z", "ghost-test"], ["ghost-test", "ghost-review"], ["ghost-review", "ghost-integrate"], ["ghost-integrate", "ghost-final-test"]]


def test_module_source_never_writes_html_or_reaches_the_network():
    source = STATIC.joinpath("m-blueprint.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "eval("):
        assert bad not in source
    assert "api.prefs.get(PREF, true)" in source
