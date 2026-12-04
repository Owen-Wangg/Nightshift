"""Config and State validation, the file lock, and the session age cap."""

from __future__ import annotations

import json
import os
import time

import pytest

from kiro_remote import config
from kiro_remote.config import Config, JobRecord, KrError, SessionRecord, State, file_lock

GOOD = {"profile": "dev", "region": "ca-central-1", "prefix": "kr", "developer": "alice", "github_user": "alice",
        "bucket": "b", "runtime_arn": "arn", "stack": "kr-alice", "idle_timeout": 3600}


@pytest.fixture(autouse=True)
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    return tmp_path


def write_config(tmp_path, **changes):
    (tmp_path / "config.json").write_text(json.dumps({**GOOD, **changes}), encoding="utf-8")


def test_good_config_loads(cfg_dir):
    write_config(cfg_dir)
    assert Config.load().idle_timeout == 3600
    write_config(cfg_dir, profile=None)
    assert Config.load().profile is None


@pytest.mark.parametrize("key,value", [("idle_timeout", "3600"), ("idle_timeout", None), ("idle_timeout", True),
                                       ("idle_timeout", 0), ("github_user", None), ("profile", 5),
                                       ("region", 1), ("bucket", [])])
def test_config_with_wrong_type_names_the_key(cfg_dir, key, value):
    write_config(cfg_dir, **{key: value})
    with pytest.raises(KrError, match=key):
        Config.load()


def job(**changes):
    base = {"id": "j1", "session": "s", "mode": "run", "repo": None, "summary": "x", "started": 1.0}
    return {**base, **changes}


def test_jobs_with_wrong_types_are_dropped_with_a_warning(cfg_dir, capsys):
    (cfg_dir / "state.json").write_text(json.dumps({"jobs": [
        job(id="ok", started=5), job(id="a", started=None), job(id="b", started="9"),
        job(id="c", started=True), job(id="d", id_=1, summary=3), job(id="e", repo=4)]}), encoding="utf-8")
    state = State.load()
    assert [j.id for j in state.jobs] == ["ok"]
    assert "ignored 5 damaged job record" in capsys.readouterr().err
    state.save()  # sorting by started must not crash


def test_unreadable_state_is_set_aside_not_overwritten(cfg_dir, monkeypatch):
    path = cfg_dir / "state.json"
    path.write_text(json.dumps({"jobs": [job()]}), encoding="utf-8")
    real = type(path).read_text

    def broken(self, *args, **kwargs):
        if self.name == "state.json":
            raise OSError("device busy")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "read_text", broken)
    state = State()
    state.add_job(JobRecord(**job(id="new", started=2.0)))
    state.save()
    monkeypatch.undo()
    assert json.loads((cfg_dir / "state.json.bad").read_text())["jobs"][0]["id"] == "j1"


def test_unreadable_state_that_cannot_be_moved_refuses_to_save(cfg_dir, monkeypatch):
    path = cfg_dir / "state.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config.Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError("busy"))
                        if self.name == "state.json" else "")

    def no_replace(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(config.os, "replace", no_replace)
    with pytest.raises(KrError, match="won't overwrite"):
        State().save()
    monkeypatch.undo()
    assert path.read_text() == "{}"


def test_lock_retries_permission_error_as_contention(cfg_dir, monkeypatch):
    real_open = os.open
    calls = {"n": 0}

    def flaky(path, flags, *args):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError("sharing violation")
        return real_open(path, flags, *args)

    monkeypatch.setattr(config.os, "open", flaky)
    with file_lock(cfg_dir / "x.lock", timeout=5):
        pass
    assert calls["n"] == 3


def test_lock_held_through_permission_errors_times_out_as_kr_error(cfg_dir, monkeypatch):
    (cfg_dir / "x.lock").write_text("held")

    def denied(path, flags, *args):
        raise PermissionError("sharing violation")

    monkeypatch.setattr(config.os, "open", denied)
    with pytest.raises(KrError, match="holding"), file_lock(cfg_dir / "x.lock", timeout=0.2):
        pass


def test_session_older_than_eight_hours_is_not_fresh_even_if_used_now():
    now = time.time()
    state = State(session="s", session_used=now,
                  sessions=[SessionRecord("s", now - 9 * 3600, now)])
    assert not state.session_is_fresh(3600)
    state.sessions = [SessionRecord("s", now - 3600, now)]
    assert state.session_is_fresh(3600)
