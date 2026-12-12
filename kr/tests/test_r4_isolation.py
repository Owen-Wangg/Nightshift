"""Module-level state must not leak from one test to the next (r4 qa4 items 1, 2, 3, 6, 8).

The tests run in file order: each `test_leaves_*` dirties state on purpose, the following
`test_next_*` sees it only when the autouse reset in conftest is missing."""

from __future__ import annotations

import contextlib
import signal
import sys

import pytest

from kiro_remote import commands, doctor, gitlocal, pool


def test_leaves_pool_hold():
    pool._HELD["leaked-session"] = contextlib.ExitStack()


def test_next_starts_without_pool_holds():
    assert not pool._HELD


def test_leaves_exec_fallback_sets():
    commands._NO_EXEC_RUN.add("sid")
    commands._NO_COMMIT_SPEC.add("sid")
    commands._NO_PATCH_SPEC.add("sid")


def test_next_starts_with_empty_exec_fallback_sets():
    assert not (commands._NO_EXEC_RUN or commands._NO_COMMIT_SPEC or commands._NO_PATCH_SPEC)


def test_leaves_git_probe_and_doctor_count():
    gitlocal._PROBE["/some/root"] = object()
    doctor._failures = 3


def test_next_starts_with_clean_probe_and_doctor_count():
    assert not gitlocal._PROBE
    assert doctor._failures == 0


@pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="no SIGALRM on this platform")
def test_leaves_alarm_handler():
    signal.signal(signal.SIGALRM, lambda *a: None)


@pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="no SIGALRM on this platform")
def test_next_has_the_default_alarm_handler():
    assert signal.getsignal(signal.SIGALRM) == signal.SIG_DFL


def test_boto3_is_not_replaced_by_the_token_vault_tests():
    """test_remote_round3 used to swap sys.modules['boto3'] for a fake; patch the real module instead."""
    pytest.importorskip("boto3")
    import test_remote_round3 as round3

    kr_src = round3.__file__
    with open(kr_src, encoding="utf-8") as fh:
        assert 'setitem(sys.modules, "boto3"' not in fh.read()
    assert sys.modules["boto3"].__file__
