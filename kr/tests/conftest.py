"""Shared test setup."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def progress_goes_to_stderr(monkeypatch):
    """Progress lines go to stdout on Windows by default, but most tests read them from stderr.

    Pin the stream so those tests give the same result on every OS. test_platform.py sets or
    removes KR_PROGRESS itself when it checks the per-platform default.
    """
    monkeypatch.setenv("KR_PROGRESS", "stderr")
