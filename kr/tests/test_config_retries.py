"""Retry branches in config.py that only fire on Windows sharing violations, simulated with PermissionError."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kiro_remote import config


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(config.time, "sleep", lambda s: None)


def _flaky(real, failures):
    calls = {"n": 0}

    def wrapper(*a, **kw):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise PermissionError("in use")
        return real(*a, **kw)

    return wrapper, calls


def test_atomic_write_retries_a_busy_replace(tmp_path, monkeypatch):
    target = tmp_path / "f.json"
    wrapper, calls = _flaky(os.replace, 2)
    monkeypatch.setattr(config.os, "replace", wrapper)
    config.atomic_write(target, "hello")
    assert target.read_text() == "hello" and calls["n"] == 3
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_atomic_write_gives_up_after_five_busy_replaces_and_cleans_up(tmp_path, monkeypatch):
    target = tmp_path / "f.json"
    wrapper, calls = _flaky(os.replace, 99)
    monkeypatch.setattr(config.os, "replace", wrapper)
    with pytest.raises(PermissionError):
        config.atomic_write(target, "x")
    assert calls["n"] == 5
    assert list(tmp_path.iterdir()) == []  # no temp file left behind


def test_unlink_if_token_retries_but_only_for_the_matching_token(tmp_path, monkeypatch):
    lock = tmp_path / "l"
    lock.write_text("mine")
    config._unlink_if_token(lock, "other")
    assert lock.exists()  # another process's lock stays
    config._unlink_if_token(lock, None)
    assert lock.exists()
    real = Path.unlink
    calls = {"n": 0}

    def flaky(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("in use")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", flaky)
    config._unlink_if_token(lock, "mine")
    assert not lock.exists() and calls["n"] == 2
