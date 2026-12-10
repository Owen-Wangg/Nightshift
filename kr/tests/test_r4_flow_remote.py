"""Round 4: small flow parser, job-cap, session and remote script fixes."""

from __future__ import annotations

import base64
import dataclasses
import json
import re
import types
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import flow as f
from kiro_remote import remote as r
from kiro_remote.config import KrError

MANIFEST = {"name": "demo", "goal": "g", "tasks": [
    {"id": "a", "branch": "agent/a", "files": ["src/a/"], "prompt": "do a"}],
    "test": {"command": "make test"}, "reviewer": {"prompt": "review"}}


def test_an_apostrophe_in_a_plain_value_does_not_hide_the_comment():
    assert f.parse_manifest_text("goal: Don't stop # note\n") == {"goal": "Don't stop"}
    assert f.parse_manifest_text("goal: 'a # b' # note\n") == {"goal": "a # b"}
    assert f.parse_manifest_text("files: [don't, 'x, y'] # note\n") == {"files": ["don't", "x, y"]}


def test_an_empty_list_item_and_an_unquoted_star_get_clear_errors():
    with pytest.raises(KrError, match="empty item in a \\[list\\]"):
        f.parse_manifest_text("files: [a, , b]\n")
    with pytest.raises(KrError, match="must be quoted"):
        f.parse_manifest_text("files:\n  - *.md\n")
    assert f.parse_manifest_text("files:\n  - '*.md'\n") == {"files": ["*.md"]}


def test_a_value_starting_with_a_bracket_that_is_not_a_list_suggests_quotes():
    with pytest.raises(KrError, match="put it in quotes"):
        f.parse_manifest_text("command: [ -f x ] && echo hi\n")


def test_json_manifests_refuse_duplicate_keys():
    with pytest.raises(KrError, match="duplicate key 'name'"):
        f.parse_manifest_text('{"name": "a", "name": "b"}')
    assert f.parse_manifest_text(json.dumps(MANIFEST))["name"] == "demo"


def test_a_fix_round_refused_by_the_job_cap_is_not_counted():
    state = f.new_state(f.validate_manifest(MANIFEST), 30)
    state = dataclasses.replace(state, started=30, fix_rounds=0)
    state = f._fix_or_stop(state, ["a"])
    assert state.outcome == "unresolved" and state.fix_rounds == 0


def test_flow_opens_no_session_when_the_s3_client_cannot_be_made(tmp_path, monkeypatch):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(MANIFEST), encoding="utf-8")
    opened = []

    class Ctx:
        cfg = types.SimpleNamespace(bucket="b", developer="d", idle_timeout=60)
        state = types.SimpleNamespace(session_is_fresh=lambda timeout: False)

        def work_session(self):
            opened.append(1)

        def s3(self):
            raise KrError("no credentials")

    monkeypatch.setattr(c, "Context", lambda *a: Ctx())
    monkeypatch.setattr(c, "resolve_repo", lambda ctx, repo: types.SimpleNamespace(
        slug="o/r", fork=None, upstream="https://github.com/o/r.git"))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx, root: {"slug": "o/r"})
    monkeypatch.setattr("kiro_remote.gitlocal.repo_root", lambda *a, **k: Path("."))
    monkeypatch.setattr(f, "existing_branches", lambda manifest, url: [])
    with pytest.raises(KrError, match="no credentials"):
        f.cmd_flow(None, None, str(path), "o/r", 20, False)
    assert not opened


def test_crlf_in_a_command_is_sent_as_lf():
    script = r.build_script("if true; then\r\necho hi\r\nfi", "tok")
    encoded = "".join(re.search(r"<<'KR_EOF'\n(.*?)\nKR_EOF", script, re.DOTALL).group(1).split())
    assert base64.b64decode(encoded) == b"if true; then\necho hi\nfi"


def test_wake_backs_off_by_doubling_up_to_ten_seconds(monkeypatch):
    busy = ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "InvokeAgentRuntime")
    outcomes = [busy] * 6 + [{"response": types.SimpleNamespace(read=lambda: b"{}")}]
    sleeps = []

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    monkeypatch.setattr(r.time, "sleep", sleeps.append)
    monkeypatch.setattr(r.random, "random", lambda: 0.0)
    monkeypatch.setattr(r, "WAKE_RETRY_SECONDS", 1000)
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    remote.wake()
    assert sleeps == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0]
