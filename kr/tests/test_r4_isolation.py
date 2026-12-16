"""Module-level state must not leak from one test to the next (r4 qa4 items 1, 2, 3, 6, 8).

Each test runs the conftest reset fixture directly around code that dirties the state, so the result
does not depend on test order or on which xdist worker runs what."""

from __future__ import annotations

import contextlib
import signal
import sys

import conftest
import pytest

from nightshift import commands, doctor, gitlocal, pool


def _fixture_body(fixture):
    """The plain generator function behind a pytest fixture (pytest 8 wraps it and refuses direct calls)."""
    getter = getattr(fixture, "_get_wrapped_function", None)
    return getter() if getter else fixture.__wrapped__


def _run_fixture_around(fixture, dirty):
    """Set up the fixture, run `dirty`, tear it down: exactly what pytest does around a test."""
    gen = _fixture_body(fixture)()
    next(gen)
    dirty()
    with pytest.raises(StopIteration):
        next(gen)


def test_reset_fixture_clears_pool_hold():
    _run_fixture_around(conftest._reset_module_state, lambda: pool._HELD.update({"leaked": contextlib.ExitStack()}))
    assert not pool._HELD


def test_reset_fixture_clears_exec_fallback_sets():
    def dirty():
        commands._NO_EXEC_RUN.add("sid")
        commands._NO_COMMIT_SPEC.add("sid")
        commands._NO_PATCH_SPEC.add("sid")

    _run_fixture_around(conftest._reset_module_state, dirty)
    assert not (commands._NO_EXEC_RUN or commands._NO_COMMIT_SPEC or commands._NO_PATCH_SPEC)


def test_reset_fixture_clears_git_probe_and_doctor_count():
    def dirty():
        gitlocal._PROBE["/some/root"] = object()
        doctor._failures = 3

    _run_fixture_around(conftest._reset_module_state, dirty)
    assert not gitlocal._PROBE
    assert doctor._failures == 0


@pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="no SIGALRM on this platform")
def test_signal_fixture_restores_the_alarm_handler():
    before = signal.getsignal(signal.SIGALRM)
    try:
        _run_fixture_around(conftest._restore_signal_handlers, lambda: signal.signal(signal.SIGALRM, lambda *a: None))
        assert signal.getsignal(signal.SIGALRM) == before
    finally:
        signal.signal(signal.SIGALRM, before)


def test_boto3_is_not_replaced_by_the_token_vault_tests():
    """test_kr_remote_locks_and_atomic_files used to swap sys.modules['boto3'] for a fake; patch the real module instead."""
    pytest.importorskip("boto3")
    import test_kr_remote_locks_and_atomic_files as round3

    kr_src = round3.__file__
    with open(kr_src, encoding="utf-8") as fh:
        assert 'setitem(sys.modules, "boto3"' not in fh.read()
    assert sys.modules["boto3"].__file__
