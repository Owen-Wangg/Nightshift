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


BROWSER_FILE_PREFIX = "test_office_browser"
MAX_BROWSER_FILES = 3  # more selected browser files than this looks like an all-file run


def browser_guard_message(paths, env) -> str:
    """Return the refusal text when a kr job selected many Chromium test files, else "".

    Only kr jobs set KR_JOB_ID, so CI and developer machines are never affected. Browser tests must
    also be switched on (KR_BROWSER_TESTS), otherwise they skip and cost nothing.
    """
    if not env.get("KR_JOB_ID") or not env.get("KR_BROWSER_TESTS") or env.get("KR_ALLOW_ALL_BROWSER") == "1":
        return ""
    files = {p for p in paths if p.rsplit("/", 1)[-1].startswith(BROWSER_FILE_PREFIX)}
    if len(files) <= MAX_BROWSER_FILES:
        return ""
    return (
        f"{len(files)} Chromium test files selected in a kr job; an all-file run takes about 18 min serially. "
        "Run only the files you touched (pytest tests/test_office_browser_x.py -n 6) or split the work with "
        "`kr shard`. To run them all on purpose, set KR_ALLOW_ALL_BROWSER=1."
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    import os

    message = browser_guard_message([str(i.path) for i in items], os.environ)
    if message:
        raise pytest.UsageError(message)


@pytest.fixture(autouse=True)
def clean_tree_fast_path_off(monkeypatch):
    """kr exec's clean-tree shortcut (commit id, no bundle) reads the real git state of the directory the test
    runs in, so switch it off; tests/test_git_calls.py puts the real function back. Also forget the per-process
    git caches between tests."""
    from kiro_remote import commands, gitlocal

    gitlocal.clear_caches()
    monkeypatch.setattr(commands, "_clean_commit", lambda root, history, find_repo: (None, find_repo()))
    yield
    gitlocal.clear_caches()


@pytest.fixture(autouse=True)
def _restore_signal_handlers():
    """Tests that run the kr-remote job runner in-process leave SIGTERM, SIGINT and SIGHUP ignored (the real
    runner exits right after). Children started later would inherit that and survive SIGTERM, so restore them."""
    import signal

    signums = [getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGHUP") if hasattr(signal, name)]
    before = {s: signal.getsignal(s) for s in signums}
    yield
    for s, handler in before.items():
        if signal.getsignal(s) != handler and handler is not None:
            try:
                signal.signal(s, handler)
            except (ValueError, OSError):
                pass


@pytest.fixture(autouse=True)
def _no_leaked_threads():
    """Fail a test that leaves a non-daemon thread running: it keeps the process (and busy loops) alive
    and slows the rest of the suite. Daemon threads are allowed. A thread that is finishing gets a short grace."""
    import threading

    before = set(threading.enumerate())
    yield
    leaked = [t for t in threading.enumerate() if t not in before and t.is_alive() and not t.daemon
              and t is not threading.main_thread()]
    for t in leaked:
        t.join(1.0)
    leaked = [t.name for t in leaked if t.is_alive()]
    assert not leaked, f"test leaked non-daemon thread(s) still running: {leaked}"
