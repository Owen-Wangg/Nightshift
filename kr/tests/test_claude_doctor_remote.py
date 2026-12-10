"""kr-remote doctor: the claude section (binary, version, one-token Bedrock check)."""

from __future__ import annotations

import subprocess
import sys
import types
from typing import ClassVar

import pytest
import test_runtime

kr_remote = test_runtime.kr_remote  # the fixture that loads kiro/kr-remote
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")


class BotoError(Exception):
    response: ClassVar[dict] = {"Error": {"Code": "AccessDeniedException"}}


def fake_boto3(monkeypatch, error=None):
    calls = []

    class Client:
        def converse(self, **kwargs):
            calls.append(kwargs)
            if error:
                raise error
            return {}

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name, region_name=None: Client()))
    return calls


@linux_only
def test_report_has_version_and_a_one_token_converse(kr_remote, monkeypatch):
    calls = fake_boto3(monkeypatch)
    monkeypatch.setattr(kr_remote.shutil, "which", lambda name: "/usr/local/bin/claude")
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "2.1.0 (Claude Code)\n", ""))
    out = kr_remote.claude_doctor_report()
    assert out["claude_version"] == "2.1.0 (Claude Code)" and out["claude_access"] is True
    assert out["claude_profile"] == "us.anthropic.claude-sonnet-5-5"
    assert calls[0]["inferenceConfig"] == {"maxTokens": 1} and calls[0]["modelId"] == out["claude_profile"]


@linux_only
def test_report_names_the_error_code_not_the_message(kr_remote, monkeypatch):
    fake_boto3(monkeypatch, BotoError("secret request details"))
    monkeypatch.setattr(kr_remote.shutil, "which", lambda name: "/usr/local/bin/claude")
    monkeypatch.setattr(kr_remote.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "2.1.0\n", ""))
    out = kr_remote.claude_doctor_report()
    assert out["claude_access"] is False and out["claude_access_error"] == "AccessDeniedException"
    assert "secret" not in str(out)


@linux_only
def test_report_without_the_binary_makes_no_bedrock_call(kr_remote, monkeypatch):
    calls = fake_boto3(monkeypatch)
    monkeypatch.setattr(kr_remote.shutil, "which", lambda name: None)
    monkeypatch.setattr(kr_remote.os, "access", lambda *a: False)
    assert kr_remote.claude_doctor_report()["claude_version"] is None and calls == []
