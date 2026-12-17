"""The all-file Chromium guard in conftest.py: only in ns jobs, only for many files, opt-out by variable."""

from __future__ import annotations

import conftest

JOB = {"NS_JOB_ID": "j1", "NS_BROWSER_TESTS": "1"}
MANY = [f"tests/test_office_browser_{n}.py" for n in "abcde"]


def test_many_browser_files_in_a_job_are_refused():
    message = conftest.browser_guard_message(MANY, JOB)
    assert "ns shard" in message and "NS_ALLOW_ALL_BROWSER=1" in message


def test_few_files_pass():
    assert conftest.browser_guard_message(MANY[:3], JOB) == ""


def test_opt_out_variable_passes():
    assert conftest.browser_guard_message(MANY, {**JOB, "NS_ALLOW_ALL_BROWSER": "1"}) == ""


def test_outside_a_ns_job_passes():
    assert conftest.browser_guard_message(MANY, {"NS_BROWSER_TESTS": "1"}) == ""


def test_browser_tests_off_passes():
    assert conftest.browser_guard_message(MANY, {"NS_JOB_ID": "j1"}) == ""


def test_other_files_are_not_counted():
    assert conftest.browser_guard_message([f"tests/test_x{n}.py" for n in range(50)], JOB) == ""
