"""Corrupt state.json values that json.loads accepts (Infinity, NaN, huge numbers) must not crash kr."""
import json

import pytest

from kiro_remote.config import State


def _write(tmp_path, monkeypatch, payload):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text(payload, encoding="utf-8")


@pytest.mark.parametrize("bad", ["1e999", "Infinity", "-Infinity", "NaN"])
def test_non_finite_job_start_is_dropped(tmp_path, monkeypatch, bad):
    job = {"id": "j", "session": "s", "mode": "run", "repo": None, "summary": "x", "started": "@@"}
    text = json.dumps({"jobs": [job]}).replace('"@@"', bad)
    _write(tmp_path, monkeypatch, text)
    assert State.load().jobs == []


@pytest.mark.parametrize("bad", ["1e999", "Infinity", "NaN"])
def test_non_finite_session_times_become_zero(tmp_path, monkeypatch, bad):
    payload = f'{{"session":"abc","session_used":{bad},"sessions":[{{"id":"abc","started":{bad},"last_used":{bad}}}]}}'
    _write(tmp_path, monkeypatch, payload)
    state = State.load()
    assert state.session_used == 0.0
    assert (state.sessions[0].started, state.sessions[0].last_used) == (0.0, 0.0)
    state.save()  # must still serialise
    json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
