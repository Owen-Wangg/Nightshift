"""kr fan --new-session: one microVM per group (new session ids for missing pool sessions), groups in parallel."""

from __future__ import annotations

import threading
import types

import pytest

from kiro_remote import commands as c
from kiro_remote.config import JobRecord, KrError, State

SID = "kr-dev-" + "a" * 32


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))


class Ctx:
    def __init__(self):
        self.cfg = types.SimpleNamespace(developer="dev")
        self.state = State()


def fan_env(monkeypatch, tmp_path, groups, n):
    ctx = Ctx()
    monkeypatch.setattr(c, "resolve_repo", lambda ctx_, arg: types.SimpleNamespace(slug="o/r", to_json=dict))
    monkeypatch.setattr(c, "engine_and_model", lambda e, m, cfg: ("kiro", m))
    monkeypatch.setattr(c, "fan_groups", lambda ctx_, count, repo=None: groups)
    path = tmp_path / "p.txt"
    path.write_text("".join(f"task {i}\n" for i in range(n)))
    return ctx, str(path)


def test_missing_groups_get_new_session_ids(monkeypatch, tmp_path):
    ctx, path = fan_env(monkeypatch, tmp_path, [(SID, [0, 1, 2])], 8)
    seen = {}
    monkeypatch.setattr(c, "_fan_spread", lambda ctx_, groups, kw: seen.setdefault("g", groups) and 0)
    assert c.cmd_fan(ctx, path, None, None, None, True) == 0
    groups = seen["g"]
    assert len(groups) == 3 and groups[0][0] == SID
    assert len({s for s, _ in groups}) == 3
    assert all(s.startswith("kr-dev-") and len(s) >= 33 for s, _ in groups)
    assert sorted(i for _, idx in groups for i in idx) == list(range(8))
    assert all(len(idx) <= c.FAN_JOBS_PER_VM for _, idx in groups)


def test_enough_idle_sessions_start_nothing_new(monkeypatch, tmp_path, capsys):
    ctx, path = fan_env(monkeypatch, tmp_path, [("s1" * 20, [0, 1, 2]), ("s2" * 20, [3, 4])], 5)
    seen = {}
    monkeypatch.setattr(c, "_fan_spread", lambda ctx_, groups, kw: seen.setdefault("g", groups) and 0)
    c.cmd_fan(ctx, path, None, None, None, True)
    assert [s for s, _ in seen["g"]] == ["s1" * 20, "s2" * 20]
    assert "start cold" not in capsys.readouterr().err


def test_groups_run_in_parallel_and_state_keeps_every_record(monkeypatch):
    ctx = Ctx()
    groups = [(f"kr-dev-{n:033d}", [n]) for n in range(4)]
    barrier = threading.Barrier(4, timeout=5)  # only passes when all four run at the same time

    def fake_cmd_fan(ctx_, _session, _indexes, _ready, **kw):
        ctx_.state.touch_session(_session, "fan")
        barrier.wait()
        ctx_.state.add_job(JobRecord(id=f"j{_indexes[0]}", session=_session, mode="run", repo="o/r",
                                     summary="x", started=float(_indexes[0] + 1), engine="kiro"))
        ctx_.state.save()
        _ready.set()
        return 0

    monkeypatch.setattr(c, "cmd_fan", fake_cmd_fan)
    real = ctx.state
    assert c._fan_spread(ctx, groups, {}) == 0
    assert ctx.state is real
    assert {j.id for j in State.load().jobs} == {"j0", "j1", "j2", "j3"}
    assert {r.id for r in State.load().sessions} == {s for s, _ in groups}


def test_one_failed_group_does_not_stop_the_others(monkeypatch):
    ctx = Ctx()
    ran = []

    def fake_cmd_fan(ctx_, _session, _indexes, _ready, **kw):
        ran.append(_session)
        if _indexes == [0]:
            raise KrError("boom")
        return 3

    monkeypatch.setattr(c, "cmd_fan", fake_cmd_fan)
    with pytest.raises(KrError, match="boom"):
        c._fan_spread(ctx, [("a" * 33, [0]), ("b" * 33, [1])], {})
    assert sorted(ran) == ["a" * 33, "b" * 33]


def test_exit_code_is_the_highest(monkeypatch):
    codes = {"a" * 33: 0, "b" * 33: 2}
    monkeypatch.setattr(c, "cmd_fan", lambda ctx_, _session, **kw: codes[_session])
    assert c._fan_spread(Ctx(), [("a" * 33, [0]), ("b" * 33, [1])], {}) == 2


def test_ctrl_c_returns_130_and_releases_holds(monkeypatch):
    released = []
    monkeypatch.setattr(c, "_release_hold", released.append)
    gate = threading.Event()

    def fake_cmd_fan(ctx_, _session, _indexes, _ready, **kw):
        _ready.set()  # started; now "waiting" for the jobs (stop-when-done)
        gate.wait(5)
        return 0

    monkeypatch.setattr(c, "cmd_fan", fake_cmd_fan)

    real_join = threading.Thread.join
    calls = {"n": 0}

    def join(self, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyboardInterrupt
        return real_join(self, timeout)

    monkeypatch.setattr(threading.Thread, "join", join)
    try:
        assert c._fan_spread(Ctx(), [("a" * 33, [0]), ("b" * 33, [1])], {}) == 130
    finally:
        gate.set()
    assert sorted(released) == ["a" * 33, "b" * 33]

