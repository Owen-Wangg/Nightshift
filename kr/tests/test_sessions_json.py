"""ns status/sessions --json, structured status filters, parallel stop --all, shared say()."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from nightshift import commands as c
from nightshift import extras, output, sessions
from nightshift.config import SessionRecord, State


def _ctx(jobs):
    state = SimpleNamespace(session=None, jobs=[], stopped=set(), session_is_fresh=lambda t: False)
    cfg = SimpleNamespace(idle_timeout=3600, bucket="b")
    return SimpleNamespace(cfg=cfg, state=state, jobs=jobs)


def _job(i, state, summary="s  x"):
    return {"id": f"job-{i}", "state": state, "mode": "run", "started_at": "", "repo": "o/r", "summary": summary}


def test_status_json_is_array_on_stdout_notes_on_stderr(monkeypatch, capsys):
    ctx = _ctx(None)
    monkeypatch.setattr(c, "_jobs_from_s3", lambda ctx: [_job(1, "running"), _job(2, "stale")])
    assert c.cmd_status(ctx, as_json=True) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert [j["id"] for j in data] == ["job-1", "job-2"]
    assert list(data[0]) == ["id", "state", "mode", "started_at", "repo", "summary", "engine", "exit_code",
                             "duration_s", "cost_usd", "cost_source", "failure_code", "failure_reason"]
    assert "S3 copy" in captured.err


def test_status_json_empty_is_empty_array(monkeypatch, capsys):
    monkeypatch.setattr(c, "_jobs_from_s3", lambda ctx: [])
    c.cmd_status(_ctx(None), as_json=True)
    assert json.loads(capsys.readouterr().out) == []


def test_status_filter_uses_records_not_table_text(monkeypatch, capsys):
    # A summary that looks like a table row must not confuse the filter.
    jobs = [_job(1, "finished:0", summary="abcdef running  x"), _job(2, "finished:3")]
    monkeypatch.setattr(c, "_jobs_from_s3", lambda ctx: jobs)
    extras.cmd_status(_ctx(None), failed=True, as_json=True)
    assert [j["id"] for j in json.loads(capsys.readouterr().out)] == ["job-2"]


def test_sessions_json(monkeypatch, capsys):
    now = time.time()
    state = State()
    state.sessions = [SessionRecord(id="s-old", mode="run", started=now - 100, last_used=now - 50),
                      SessionRecord(id="s-unknown", mode="run", started=0, last_used=0)]
    state.session = "s-old"
    monkeypatch.setattr(State, "load", classmethod(lambda cls: state))
    assert sessions.cmd_sessions(_ctx(None), as_json=True) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["id"] == "s-old" and rows[0]["current"] and rows[0]["probably_alive"]
    assert rows[1]["age_seconds"] is None and rows[1]["probably_alive"] is False


def test_stop_all_runs_in_parallel(monkeypatch, capsys):
    state = State()
    state.sessions = [SessionRecord(id=f"sess-{i}xxxx", mode="run", started=1, last_used=1) for i in range(4)]
    monkeypatch.setattr(State, "load", classmethod(lambda cls: state))
    monkeypatch.setattr(State, "save", lambda self: None)
    barrier = threading.Barrier(4, timeout=5)  # only passes if all four stops run at once

    def remote(session_id):
        return SimpleNamespace(stop=lambda: barrier.wait() >= 0)

    ids = [r.id for r in state.sessions]
    ctx = SimpleNamespace(cfg=SimpleNamespace(idle_timeout=3600), remote=remote)
    assert sessions.stop_all(ctx) == 0
    err = capsys.readouterr().err
    labels = [line.split(":")[0] for line in err.splitlines() if ": stopped" in line]
    assert labels == [f"...{i[-6:]}" for i in ids]  # order follows the targets


def test_say_is_shared():
    assert sessions.say is output.say and extras.say is output.say
