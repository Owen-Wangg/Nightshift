"""kr merge's commit-id fast path and the warm venv of the merge test gate."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from kiro_remote import commands as c
from kiro_remote import merge as m
from kiro_remote import merge_remote as mr
from kiro_remote.gitlocal import RepoSpec

RESULT = {"status": "ok", "into": "agent/integration-x", "merged": ["agent/a"], "pushed": True, "conflicted": [],
          "refused": [], "skipped": [], "conflict_pairs": [], "test_exit": 0, "head": "f" * 40, "seconds": {}}


class _Remote:
    session_id = "s-1234567890"

    def __init__(self):
        self.events = []

    def preopen(self):
        self.events.append("preopen")

    def close_preopen(self):
        self.events.append("close")


class _State:
    session = "s-1234567890"

    def touch_session(self, s):
        pass

    def save(self):
        pass

    def session_is_fresh(self, idle):
        return True


def _setup(monkeypatch, commit, recorded=False):
    ctx = type("Ctx", (), {})()
    ctx.state, ctx.cfg = _State(), type("Cfg", (), {"idle_timeout": 60})()
    remote = _Remote()
    ctx.work_session = lambda new, mode="run": remote
    seen = {}
    monkeypatch.setattr(c, "resolve_repo", lambda ctx, arg: RepoSpec("o/r", "https://github.com/o/r.git",
                                                                      "https://github.com/me/r.git"))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx, root: {"slug": "o/r", "upstream": None, "remotes": []})
    monkeypatch.setattr(c, "_clean_commit", lambda root, history, find: (commit, find()))
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda: Path("."))

    def imp(ctx, remote, root, job_id, repo, history, *a, **k):
        seen["import"] = k
        seen["shell"] = c._ONESHELL.get()
        seen["events"] = list(remote.events)
        if recorded:
            seen["shell"].recorded = True

    monkeypatch.setattr(c, "_import_changes", imp)
    monkeypatch.setattr(c, "_start_recorded", lambda *a: seen.setdefault("started", a))

    def follow(remote, job_id, reader=None):
        seen["reader"] = reader
        sys.stdout.write("KR_MERGE_RESULT " + json.dumps(RESULT) + "\n")
        return "0"

    monkeypatch.setattr(c, "follow", follow)
    return ctx, remote, seen


def test_merge_sends_the_commit_id_in_one_shell_with_the_shell_preopened(monkeypatch):
    ctx, remote, seen = _setup(monkeypatch, "a" * 40)
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "t", False, None)
    assert seen["import"] == {"commit": "a" * 40}
    assert isinstance(seen["shell"], c._OneShell) and seen["events"] == ["preopen"]
    assert remote.events == ["preopen", "close"]
    assert "started" in seen  # not recorded by the shell: the three-shell path starts it


def test_merge_without_a_pushed_clean_head_sends_the_bundle(monkeypatch):
    ctx, _, seen = _setup(monkeypatch, None)
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "t", False, None)
    assert seen["import"] == {}


def test_merge_follows_the_shell_log_and_skips_the_second_start(monkeypatch):
    ctx, _, seen = _setup(monkeypatch, "a" * 40, recorded=True)
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "t", False, None)
    assert "started" not in seen and seen["reader"] is seen["shell"].reader


def test_merge_does_not_preopen_a_session_that_may_be_asleep(monkeypatch):
    ctx, _, seen = _setup(monkeypatch, "a" * 40)
    ctx.state.session_is_fresh = lambda idle: False
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "t", False, None)
    assert seen["events"] == []


def test_merge_with_the_session_ship_woke_preopens(monkeypatch):
    ctx, remote, seen = _setup(monkeypatch, "a" * 40)
    ctx.state.session_is_fresh = lambda idle: False
    m.cmd_merge(ctx, ["agent/*"], "main", "agent/integration-x", "t", False, None, remote=remote)
    assert seen["events"] == ["preopen"]


# ---------------------------------------------------------------- warm venv


class _Git:
    def __init__(self, listing):
        self.listing = listing

    def out(self, *args, **kw):
        return self.listing


def _uv_path(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    name = "uv.exe" if os.name == "nt" else "uv"
    (bin_dir / name).write_text("", encoding="utf-8")
    (bin_dir / name).chmod(0o755)
    return {"PATH": str(bin_dir)}


def test_venv_key_follows_the_lock_content_and_python():
    assert mr.venv_key(b"a", "py3.12") == mr.venv_key(b"a", "py3.12")
    assert mr.venv_key(b"a", "py3.12") != mr.venv_key(b"b", "py3.12")
    assert mr.venv_key(b"a", "py3.12") != mr.venv_key(b"a", "py3.9")


def test_warm_venv_path_is_keyed_by_the_lock_hash(tmp_path):
    (tmp_path / "kr").mkdir()
    (tmp_path / "kr" / "uv.lock").write_bytes(b"one")
    env, git = _uv_path(tmp_path), _Git("kr/uv.lock\0")
    cache = str(tmp_path / "cache")
    first = mr.warm_venv_path(str(tmp_path), git, env, cache)
    assert first and first.startswith(cache)
    assert mr.warm_venv_path(str(tmp_path), git, env, cache) == first
    (tmp_path / "kr" / "uv.lock").write_bytes(b"two")
    assert mr.warm_venv_path(str(tmp_path), git, env, cache) != first


@pytest.mark.parametrize("listing", ["", "a/uv.lock\0b/uv.lock\0"])
def test_warm_venv_path_needs_exactly_one_lock(tmp_path, listing):
    assert mr.warm_venv_path(str(tmp_path), _Git(listing), _uv_path(tmp_path), str(tmp_path / "cache")) is None


def test_warm_venv_path_respects_a_chosen_venv_and_a_missing_uv(tmp_path):
    (tmp_path / "uv.lock").write_bytes(b"x")
    env = _uv_path(tmp_path)
    assert mr.warm_venv_path(str(tmp_path), _Git("uv.lock\0"), dict(env, UV_PROJECT_ENVIRONMENT="/mine")) is None
    assert mr.warm_venv_path(str(tmp_path), _Git("uv.lock\0"), {"PATH": str(tmp_path / "empty")}) is None


@pytest.mark.skipif(os.name == "nt", reason="the merge job runs on the Linux VM")
def test_run_test_command_passes_the_venv_and_keeps_the_exit_code(tmp_path):
    (tmp_path / "uv.lock").write_bytes(b"x")
    env = dict(_uv_path(tmp_path), KR_TEST_OUT=str(tmp_path / "out.txt"))
    code = mr.run_test_command('printf %s "$UV_PROJECT_ENVIRONMENT" > "$KR_TEST_OUT"; exit 3', str(tmp_path),
                               _Git("uv.lock\0"), env, str(tmp_path / "cache"))
    assert code == 3
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == mr.warm_venv_path(
        str(tmp_path), _Git("uv.lock\0"), env, str(tmp_path / "cache"))


@pytest.mark.skipif(os.name == "nt", reason="the merge job runs on the Linux VM")
def test_run_test_command_without_a_lock_leaves_the_venv_unset(tmp_path):
    env = dict(_uv_path(tmp_path), KR_TEST_OUT=str(tmp_path / "out.txt"))
    assert mr.run_test_command('printf "%s" "${UV_PROJECT_ENVIRONMENT-unset}" > "$KR_TEST_OUT"', str(tmp_path),
                               _Git(""), env) == 0
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "unset"
