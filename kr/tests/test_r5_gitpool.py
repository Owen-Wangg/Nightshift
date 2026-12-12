"""r5-gitpool: Windows symlink targets, Ctrl+C-friendly joins, top-up log truncation."""
from __future__ import annotations

import threading
import types
from pathlib import Path

from kiro_remote import gitlocal, pool


def _target(monkeypatch, link: str) -> str | None:
    monkeypatch.setattr(gitlocal, "os", types.SimpleNamespace(name="nt", readlink=lambda p: link))
    return gitlocal._link_target(Path("x"))


def test_windows_relative_target_uses_slashes(monkeypatch):
    assert _target(monkeypatch, "..\\lib\\a.txt") == "../lib/a.txt"


def test_windows_absolute_targets_are_skipped(monkeypatch):
    for link in ("\\\\?\\C:\\Users\\me\\x", "C:\\x", "\\\\?\\UNC\\srv\\share\\x", "\\abs", "//?/D:/y"):
        assert _target(monkeypatch, link) is None, link


def test_posix_target_keeps_backslash(monkeypatch):
    monkeypatch.setattr(gitlocal, "os", types.SimpleNamespace(name="posix", readlink=lambda p: "a\\b"))
    assert gitlocal._link_target(Path("x")) == "a\\b"


def test_join_helper_never_blocks_untimed():
    calls = []

    class Fake:
        n = 0

        def is_alive(self):
            Fake.n += 1
            return Fake.n < 3

        def join(self, timeout=None):
            calls.append(timeout)

    gitlocal._join(Fake())
    assert calls and all(t is not None for t in calls)


def test_keep_claimed_join_is_timed(monkeypatch):
    seen = []
    real = threading.Thread.join

    def spy(self, timeout=None):
        seen.append(timeout)
        return real(self, timeout)
    monkeypatch.setattr(threading.Thread, "join", spy)
    monkeypatch.setattr(pool, "refresh", lambda sid: None)
    with pool.keep_claimed("s", every=0.01):
        pass
    assert all(t is not None for t in seen)


def test_topup_log_over_limit_is_moved_aside_when_truncation_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(pool, "config_dir", lambda: tmp_path)
    log = tmp_path / "pool-topup.log"
    log.write_bytes(b"x" * 20)
    monkeypatch.setattr(pool, "TOPUP_LOG_MAX", 5)
    real = Path.write_bytes

    def refuse(self, data):
        if self == log:
            raise PermissionError("held")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", refuse)
    monkeypatch.setattr(pool.subprocess, "Popen", lambda *a, **k: types.SimpleNamespace())
    pool._spawn_topup(types.SimpleNamespace(cfg=types.SimpleNamespace()), 1)
    assert (tmp_path / "pool-topup.log.old").read_bytes() == b"x" * 20
    assert log.stat().st_size == 0
