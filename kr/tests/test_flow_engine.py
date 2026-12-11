"""kr flow: the optional engine keys of the manifest."""

from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from kiro_remote import commands as c
from kiro_remote import flow as f
from kiro_remote.config import Config, KrError

REPO = types.SimpleNamespace(slug="o/r", to_json=lambda: {"slug": "o/r", "upstream": "u", "fork": "f"})
EXEC_REPO = {"slug": "o/r", "upstream": "u", "remotes": {}}


def data(**changes) -> dict:
    base = {"name": "demo", "goal": "g", "planner": {"prompt": "plan"}, "tasks": [
        {"id": "a", "branch": "agent/a", "files": ["src/a/"], "prompt": "do a"},
        {"id": "b", "branch": "agent/b", "files": ["src/b/"], "prompt": "do b"}],
        "test": {"command": "make test"}, "reviewer": {"prompt": "review"}}
    base.update(changes)
    return base


def engines(state) -> dict:
    return {r.key: r.engine for r in state.pending}


def ok(state):
    if state.phase == "plan":
        plan = f"{f.mark('KR_PLAN_BEGIN')}\nthe plan\n{f.mark('KR_PLAN_END')}"
        return f.advance(state, {r.key: f.JobResult("p", 0, plan) for r in state.pending})
    return f.advance(state, {r.key: f.JobResult("j-" + r.key, 0, "KR_CHANGED_DONE" if r.kind == "test" else "")
                             for r in state.pending})


def to_review(m, **kw):
    state = f.new_state(m, 30, **kw)
    state = ok(ok(ok(state)))  # plan, work, test
    assert state.phase == "review"
    return state


# ------------------------------------------------------------------ validation


def test_no_engine_key_leaves_every_request_without_an_engine():
    m = f.validate_manifest(data())
    assert (m.engine, m.planner_engine, m.reviewer_engine) == (None, None, None)
    state = f.new_state(m, 30)
    assert engines(state) == {"plan:-:0": None}
    assert engines(ok(state)) == {"work:a:0": None, "work:b:0": None}
    assert engines(to_review(m)) == {"review:-:0": None}


def test_engine_keys_are_read_and_normalised():
    d = data(engine=" Kiro ", planner={"prompt": "p", "engine": "claude"}, reviewer={"prompt": "r", "engine": "KIRO"})
    d["tasks"][0]["engine"] = "claude"
    m = f.validate_manifest(d)
    assert (m.engine, m.planner_engine, m.reviewer_engine) == ("kiro", "claude", "kiro")
    assert [t.engine for t in m.tasks] == ["claude", None]


def test_unknown_engines_are_listed_with_the_other_problems():
    d = data(engine="gpt", planner={"prompt": "p", "engine": 3}, reviewer={"prompt": "r", "engine": ""}, goal="")
    d["tasks"][1]["engine"] = ["kiro"]
    with pytest.raises(KrError) as error:
        f.validate_manifest(d)
    text = str(error.value)
    for where in ("engine: 'gpt'", "planner.engine: 3", "reviewer.engine: ''", "tasks[2].engine: ['kiro']", "goal:"):
        assert where in text
    assert "kiro, claude" in text


def test_engine_is_allowed_in_planner_reviewer_and_tasks_only():
    d = data(test={"command": "x", "engine": "kiro"})
    with pytest.raises(KrError, match=r"test\.engine: unknown key"):
        f.validate_manifest(d)
    d = data()
    d["tasks"][0]["colour"] = "red"
    with pytest.raises(KrError, match=r"allowed: branch, engine, files, id, prompt"):
        f.validate_manifest(d)


# ------------------------------------------------------------------ which engine each job gets


def test_top_level_engine_applies_to_all_agent_jobs():
    m = f.validate_manifest(data(engine="kiro"))
    state = f.new_state(m, 30)
    assert engines(state) == {"plan:-:0": "kiro"}
    assert engines(ok(state)) == {"work:a:0": "kiro", "work:b:0": "kiro"}
    assert engines(to_review(m)) == {"review:-:0": "kiro"}


def test_task_planner_and_reviewer_engines_override_the_top_level_one():
    d = data(engine="kiro", planner={"prompt": "p", "engine": "claude"}, reviewer={"prompt": "r", "engine": "claude"})
    d["tasks"][1]["engine"] = "claude"
    m = f.validate_manifest(d)
    state = f.new_state(m, 30)
    assert engines(state) == {"plan:-:0": "claude"}
    assert engines(ok(state)) == {"work:a:0": "kiro", "work:b:0": "claude"}
    assert engines(to_review(m)) == {"review:-:0": "claude"}


def test_overrides_without_a_top_level_engine_leave_the_others_on_the_default():
    d = data()
    d["tasks"][0]["engine"] = "kiro"
    state = ok(f.new_state(f.validate_manifest(d), 30))
    assert engines(state) == {"work:a:0": "kiro", "work:b:0": None}


def test_fix_rounds_use_the_engine_of_their_task():
    d = data(engine="kiro")
    d["tasks"][1]["engine"] = "claude"
    state = ok(ok(f.new_state(f.validate_manifest(d), 30)))  # plan, work
    state = f.advance(state, {r.key: f.JobResult("t", 1, "red") for r in state.pending})
    assert state.phase == "fix"
    assert engines(state) == {"fix:a:1": "kiro", "fix:b:1": "claude"}


def test_resolve_integrator_uses_the_top_level_engine_not_the_reviewer_one():
    m = f.validate_manifest(data(engine="kiro", reviewer={"prompt": "r", "engine": "claude"}))
    state = to_review(m, resolve=True)
    verdict = f"{f.mark('KR_REVIEW_DONE')}"
    state = f.advance(state, {"review:-:0": f.JobResult("r", 0, verdict)})
    assert state.phase == "integrate" and engines(state) == {"integrate:-:0": "kiro"}
    # the default integrator is a command job: no engine
    plain = f.integrate_request(m)
    assert plain.command and plain.engine is None


# ------------------------------------------------------------------ plan, spec and job record


def test_dry_run_plan_shows_the_engine_per_job(monkeypatch):
    monkeypatch.setenv("KR_ENGINE", "claude")
    d = data(engine="kiro", reviewer={"prompt": "r", "engine": "claude"})
    d["tasks"][1]["engine"] = "claude"
    out = f.format_plan(f.validate_manifest(d), 20, None)
    assert "plan      1 job, read-only, engine kiro" in out
    assert "a: branch agent/a, files src/a/, engine kiro" in out
    assert "b: branch agent/b, files src/b/, engine claude" in out
    assert "review    1 job, read-only, engine claude" in out


def test_dry_run_plan_shows_the_default_engine_when_no_key_is_set(monkeypatch):
    monkeypatch.setenv("KR_ENGINE", "kiro")
    out = f.format_plan(f.validate_manifest(data()), 20, None)
    assert out.count("engine kiro (default)") == 4  # planner, two tasks, reviewer


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    return c.Context()


class Remote:
    session_id = "sess-0123456789"

    def wake(self):
        pass


@pytest.mark.parametrize("default", ["kiro", "claude"])
def test_starter_puts_each_request_engine_in_its_spec_and_job_record(ctx, monkeypatch, default):
    monkeypatch.setenv("KR_ENGINE", default)
    calls = []
    monkeypatch.setattr(c, "_start_many", lambda remote, jobs: calls.append(jobs) or
                        [{"job": j, "ok": True} for j, _ in jobs])
    out = f.RuntimeStarter(ctx, Remote(), REPO, Path("."), EXEC_REPO).start([
        f.JobRequest("k", "work", prompt="p", engine="kiro"),
        f.JobRequest("c", "work", prompt="p", engine="claude"),
        f.JobRequest("d", "work", prompt="p")])
    specs = [spec for _, spec in calls[0]]
    assert [s.get("engine") for s in specs] == [None, "claude", "claude" if default == "claude" else None]
    recorded = {j.id: j.engine for j in ctx.state.jobs}
    assert [recorded[out[k].job_id] for k in "kcd"] == ["kiro", "claude", default]
