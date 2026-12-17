"""r1-vmruntime: faster log follow, call-time kill grace, gzip level 1 in kiro/ns-remote."""

from __future__ import annotations

import io
import itertools
import sys
import types

import pytest
from test_durable_results import load_ns_remote  # noqa: F401  (fixture ns_remote)

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote runs on Linux")


class _Out:
    def __init__(self):
        self.buffer = io.BytesIO()


def _follow_setup(ns_remote, monkeypatch, tmp_path, framed):
    log_dir = tmp_path / "job"
    log_dir.mkdir()
    (log_dir / "output.log").write_bytes(b"hello\n")
    monkeypatch.setattr(ns_remote, "job_dir", lambda job_id: log_dir)
    clock = {"t": 0.0}
    sleeps, states = [], []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["t"] += seconds

    def fake_state(job_id):
        states.append(clock["t"])
        return "running" if clock["t"] < 1.0 else "finished:0"

    monkeypatch.setattr(ns_remote, "time", types.SimpleNamespace(sleep=fake_sleep, monotonic=lambda: clock["t"]))
    monkeypatch.setattr(ns_remote, "job_state", fake_state)
    monkeypatch.setattr(ns_remote.sys, "stdout", _Out())
    fn = ns_remote.cmd_logs_framed if framed else ns_remote.cmd_logs
    fn("j", True, 0)
    return sleeps, states


@linux_only
@pytest.mark.parametrize("framed", [False, True])
def test_follow_sleeps_a_tenth_and_polls_state_every_half_second(ns_remote, monkeypatch, tmp_path, framed):
    sleeps, states = _follow_setup(ns_remote, monkeypatch, tmp_path, framed)
    assert set(sleeps) == {0.1}
    assert len(sleeps) >= 10
    gaps = [round(b - a, 3) for a, b in itertools.pairwise(states[:-1])]
    assert gaps and all(g >= 0.5 for g in gaps)
    assert states[0] == 0.0


@linux_only
def test_kill_grace_is_read_at_call_time(ns_remote, monkeypatch):
    assert ns_remote.kill_process_group.__defaults__ == (None,)
    seen = []
    clock = {"t": 0.0}
    monkeypatch.setattr(ns_remote, "KILL_GRACE_SECONDS", 0.2)
    monkeypatch.setattr(
        ns_remote, "time", types.SimpleNamespace(monotonic=lambda: clock["t"], sleep=lambda s: clock.update(t=clock["t"] + s))
    )
    monkeypatch.setattr(ns_remote.os, "killpg", lambda pid, sig: seen.append(sig))
    monkeypatch.setattr(ns_remote, "group_has_only_zombies", lambda pid: False)
    proc = types.SimpleNamespace(pid=999999, poll=lambda: None, wait=lambda timeout=None: 0)
    ns_remote.kill_process_group(proc)
    assert clock["t"] < 1.0  # the shortened grace was used, not 5 s
    assert seen[-1] == ns_remote.signal.SIGKILL


@linux_only
def test_fetch_archive_uses_gzip_level_one(ns_remote):
    from test_durable_results import SCRIPT

    assert 'tarfile.open(str(archive), "w:gz", compresslevel=1)' in SCRIPT.read_text(encoding="utf-8")
