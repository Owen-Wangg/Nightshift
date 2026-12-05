"""Regression tests for the flow audit findings (overlap, decorated findings, workflow globs)."""

import pytest

from kiro_remote import flow


@pytest.mark.parametrize("a,b", [("src", "src/ui/**"), ("src/ui/**", "src"), ("src/", "src/ui/*.py")])
def test_folder_and_glob_inside_it_overlap(a, b):
    assert flow.files_overlap(a, b)


def test_unrelated_folder_and_glob_do_not_overlap():
    assert not flow.files_overlap("docs", "src/ui/**")


def test_decorated_finding_line_is_still_a_finding():
    findings = flow.parse_review("\u2022 KR_FINDING api: broken\nKR_REVIEW_DONE")[1]
    assert findings == [("api", "broken")]


def test_decorated_malformed_finding_is_flagged():
    assert flow.malformed_findings("\u23fa KR_FINDING api no colon")


@pytest.mark.parametrize("entry", ["*", ".*", ".git*/**", "**", "."])
def test_globs_that_reach_workflows_are_rejected(entry):
    errors: list[str] = []
    assert flow._files([entry], errors, "task.files") == ()
    assert errors


def test_ordinary_entries_still_accepted():
    errors: list[str] = []
    assert flow._files(["src/ui/", "README.md"], errors, "task.files") == ("src/ui/", "README.md")
    assert not errors
