"""Regression tests for the flow audit findings (overlap, decorated findings, workflow globs)."""

import subprocess
import types

import pytest
from botocore.exceptions import ClientError

from kiro_remote import flow
from kiro_remote.config import KrError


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


# ---- round 3: parser, quoted paths, stale branches, crashed jobs

BASE = "name: demo\ngoal: g\ntest:\n  command: make\nreviewer:\n  prompt: r\ntasks:\n"


def _manifest(task_id="a", branch="agent/a", name="demo"):
    return BASE.replace("name: demo", f"name: {name}") + (
        f"  - id: {task_id}\n    branch: {branch}\n    files: [a/]\n    prompt: p\n")


def _validate(text):
    return flow.validate_manifest(flow.parse_manifest_text(text))


def test_nested_sequence_is_rejected():
    with pytest.raises(KrError, match="nested lists"):
        flow.parse_manifest_text("a:\n  - - x\n")


@pytest.mark.parametrize("text", [_manifest(name="2024"), _manifest(task_id="007")])
def test_unquoted_numbers_get_a_quote_hint(text):
    with pytest.raises(KrError, match="put it in quotes"):
        _validate(text)


def test_unquoted_number_branch_gets_a_quote_hint():
    with pytest.raises(KrError, match="must be quoted"):
        _validate(_manifest(branch="123"))


def test_quoted_numbers_are_accepted():
    assert _validate(_manifest(task_id='"007"', name='"2024"')).tasks[0].id == "007"


def test_git_quoted_paths_are_unquoted():
    assert flow.unquote_git_path('"caf\\303\\251.py"') == "caf\u00e9.py"
    assert flow.unquote_git_path('"a\\tb\\"c\\\\d"') == 'a\tb"c\\d'
    assert flow.unquote_git_path("src/a.py") == "src/a.py"
    log = 'KR_CHANGED "src/caf\\303\\251.py"\nKR_CHANGED_DONE\n'
    assert flow.changed_files(log) == ["src/caf\u00e9.py"]


def test_the_check_command_turns_quotepath_off():
    assert "core.quotepath=off" in flow.exec_test_command("agent/a", "x", check_files=True)


class _S3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        return {"Body": types.SimpleNamespace(read=lambda: self.objects[Key].encode())}


def test_a_dead_heartbeat_ends_the_wait_and_a_fresh_or_missing_one_does_not():
    prefix = "agents/users/jane/jobs/j1/"
    now = 100000.0

    def reader(objects):
        return flow.S3Reader(_S3(objects), "b", "jane", now=lambda: now)

    stale = reader({prefix + "heartbeat": str(int(now - 2000))}).read("j1")
    assert stale.exit_code is None and stale.job_id == "j1" and "heartbeat" in stale.error
    assert reader({prefix + "heartbeat": str(int(now - 30))}).read("j1") is None
    assert reader({}).read("j1") is None
    assert reader({prefix + "heartbeat": "junk"}).read("j1") is None


def test_existing_branches_lists_leftovers_and_reports_failures(monkeypatch):
    manifest = _validate(_manifest())

    def fake(code, out):
        monkeypatch.setattr(flow.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, code, out, ""))

    fake(0, "abc\trefs/heads/agent/a\nabd\trefs/heads/agent/integration-demo\n")
    assert flow.existing_branches(manifest, "https://x") == ["agent/a", "agent/integration-demo"]
    fake(128, "")
    assert flow.existing_branches(manifest, "https://x") is None
    fake(0, "")
    assert flow.existing_branches(manifest, "https://x") == []
