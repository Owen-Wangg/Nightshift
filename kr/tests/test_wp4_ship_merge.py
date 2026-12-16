"""WP4: git network guards in ship.run, merge exit code, ship session stop and the recovery message."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest
from test_merge import RESULT, _fake_job

from nightshift import commands as c
from nightshift import merge as m
from nightshift import ship
from nightshift.config import KrError


def _capture_run(monkeypatch, exc=None):
    seen = []

    def fake(args, **kw):
        seen.append((args, kw))
        if exc:
            raise exc
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(ship.subprocess, "run", fake)
    return seen


@pytest.mark.parametrize("sub,seconds", [("ls-remote", 60), ("fetch", 60), ("push", 120), ("status", None)])
def test_git_runs_without_stdin_prompt_and_with_a_timeout(monkeypatch, sub, seconds):
    seen = _capture_run(monkeypatch)
    ship.run(["git", sub])
    kw = seen[0][1]
    assert kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == seconds
    assert kw["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_gh_is_not_given_a_git_env_or_timeout(monkeypatch):
    seen = _capture_run(monkeypatch)
    ship.run(["gh", "pr", "list"])
    assert seen[0][1]["env"] is None and seen[0][1]["timeout"] is None


def test_a_timeout_becomes_a_kr_error_naming_gh_auth_login(monkeypatch):
    _capture_run(monkeypatch, subprocess.TimeoutExpired(["git", "push"], 120))
    with pytest.raises(KrError, match=r"timed out after 120 s.*gh auth login"):
        ship.run(["git", "push", "origin"], check=False)


def test_flow_ls_remote_has_no_stdin_and_no_prompt(monkeypatch):
    from nightshift import flow
    seen = []

    def fake(args, **kw):
        seen.append(kw)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(flow.subprocess, "run", fake)
    manifest = type("M", (), {"tasks": [], "integration_branch": "agent/integration-x"})()
    assert flow.existing_branches(manifest, "origin") == []
    assert seen[0]["stdin"] == subprocess.DEVNULL and seen[0]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert seen[0]["timeout"] == 60


def test_merge_could_not_run_exits_1_not_2(monkeypatch, capsys):
    ctx, _ = _fake_job(monkeypatch, "")
    err = "KR_MERGE_RESULT " + json.dumps(dict(RESULT, status="error", conflicted=[], pushed=False)) + "\n"
    monkeypatch.setattr(c, "_import_changes", lambda *a, **k: None)
    monkeypatch.setattr(c, "follow", lambda *a, **k: (sys.stdout.write(err), "2")[1])
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None) == 1
    monkeypatch.setattr(c, "follow", lambda *a, **k: (sys.stdout.write(err), "9")[1])
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None) == 9


class FakeRemote:
    session_id = "s2"

    def __init__(self):
        self.stopped = 0

    def wake(self):
        pass

    def stop(self):
        self.stopped += 1


class Ctx:
    def __init__(self):
        self.state = type("S", (), {"session": "s1"})()
        self.remote = FakeRemote()

    def work_session(self, new, mode):
        return self.remote


@pytest.mark.parametrize("code,stopped", [(0, 1), (7, 0)])
def test_ship_stops_its_session_on_success_and_prints_the_hint_otherwise(monkeypatch, capsys, code, stopped):
    ctx = Ctx()
    monkeypatch.setattr(ship, "repo_root", lambda: "/r")
    monkeypatch.setattr(ship, "preflight", lambda *a, **k: {})
    monkeypatch.setattr(ship, "_ship", lambda *a, **k: code)
    assert ship.cmd_ship(ctx, ["agent/*"], "integration/x", "t", None, None) == code
    cap = capsys.readouterr()
    out = cap.out + cap.err
    assert ctx.remote.stopped == stopped
    assert ("ns stop --session s2" in out) == (code != 0)


def test_failed_pr_merge_says_use_a_new_into_and_names_the_branch(monkeypatch, capsys):
    det = {"fork": "me/r", "upstream": "o/r", "fork_remote": "origin", "upstream_remote": "upstream"}
    monkeypatch.setattr(ship, "open_prs", lambda *a, **k: [])

    def boom(args, **k):
        if args[:3] == ["gh", "pr", "merge"]:
            raise KrError("gh failed")
        return subprocess.CompletedProcess(args, 0, "https://github.com/o/r/pull/1\n", "")

    monkeypatch.setattr(ship, "run", boom)
    monkeypatch.setattr(ship, "squash_body", lambda *a, **k: "body")
    with pytest.raises(KrError):
        ship.open_and_merge_pr("/r", det, "agent/integration-x", "t", "abc")
    cap = capsys.readouterr()
    out = cap.out + cap.err
    assert "use a new --into" in out and "git push origin --delete agent/integration-x" in out
    assert "run kr ship again" not in out
