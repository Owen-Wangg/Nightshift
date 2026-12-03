"""Regression tests for the audit findings in cli, config and provisioning."""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from kiro_remote import cli, config
from kiro_remote import provisioning as p
from kiro_remote.config import Config, KrError, State

GOOD = {"profile": None, "region": "ca-central-1", "prefix": "kr", "developer": "alice", "github_user": "alice",
        "bucket": "b", "runtime_arn": "arn", "stack": "kr-alice", "idle_timeout": 3600}


@pytest.fixture(autouse=True)
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _client_error(code="AccessDenied"):
    return ClientError({"Error": {"Code": code, "Message": "nope"}}, "Op")


def test_build_image_accepts_allow_dirty_and_passes_it_on(monkeypatch):
    seen = {}
    monkeypatch.setattr(p, "admin_build_image", lambda *args: seen.update(args=args) or 0)
    assert cli.main(["admin", "build-image", "--allow-dirty"]) == 0
    assert seen["args"][-1] is True
    assert cli.main(["admin", "build-image"]) == 0
    assert seen["args"][-1] is False


@pytest.mark.parametrize("value", ["59", "28801", "0", "-5"])
def test_onboard_rejects_idle_timeout_before_any_aws_call(monkeypatch, value, capsys):
    monkeypatch.setattr(p, "make_session", lambda *a: pytest.fail("AWS must not be touched"))
    with pytest.raises(SystemExit) as exit_info:  # rejected by the argparse type, exit code 2 as before
        cli.main(["onboard", "--idle-timeout", value])
    assert exit_info.value.code == 2
    assert "--idle-timeout" in capsys.readouterr().err


def test_main_reports_aws_errors_without_a_traceback(monkeypatch, capsys):
    def boom(args):
        raise _client_error("NoSuchBucket")

    monkeypatch.setattr(cli, "_dispatch", boom)
    monkeypatch.delenv("KR_DEBUG", raising=False)
    assert cli.main(["status"]) == 2
    assert "kr: NoSuchBucket" in capsys.readouterr().err
    monkeypatch.setenv("KR_DEBUG", "1")
    with pytest.raises(ClientError):
        cli.main(["status"])


def test_upgrade_without_a_published_image_is_a_kr_error(monkeypatch, cfg_dir):
    (cfg_dir / "config.json").write_text(json.dumps(GOOD), encoding="utf-8")
    ssm = MagicMock()
    ssm.get_parameter.side_effect = _client_error("ParameterNotFound")
    session = MagicMock()
    session.client.return_value = ssm
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(KrError, match="build-image"):
        p.cmd_upgrade(None, None)


def test_poll_build_retries_transient_errors(monkeypatch):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    codebuild = MagicMock()
    codebuild.batch_get_builds.side_effect = [_client_error("ThrottlingException"), {"builds": [{"x": 1}]}]
    assert p._poll_build(codebuild, "b-1") == {"x": 1}
    codebuild.batch_get_builds.side_effect = _client_error("ThrottlingException")
    with pytest.raises(ClientError):
        p._poll_build(codebuild, "b-1", tries=2)


def test_git_config_reads_utf8_and_survives_missing_git(monkeypatch):
    seen = {}

    def run(*args, **kwargs):
        seen.update(kwargs)
        return MagicMock(stdout="José\n")

    monkeypatch.setattr(p.subprocess, "run", run)
    assert p._git_config("user.name") == "José"
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"
    monkeypatch.setattr(p.subprocess, "run", MagicMock(side_effect=PermissionError))
    assert p._git_config("user.name") is None


@pytest.mark.parametrize("stopped", [5, "abc", {"a": 1}])
def test_malformed_stopped_does_not_crash_state_load(cfg_dir, stopped):
    (cfg_dir / "state.json").write_text(json.dumps({"stopped": stopped}), encoding="utf-8")
    assert State.load().stopped == []


@pytest.mark.parametrize("timeout", [59, 28801])
def test_config_idle_timeout_outside_template_bounds_is_rejected(cfg_dir, timeout):
    (cfg_dir / "config.json").write_text(json.dumps({**GOOD, "idle_timeout": timeout}), encoding="utf-8")
    with pytest.raises(KrError, match="idle_timeout"):
        Config.load()


def test_atomic_write_retries_when_the_target_is_briefly_locked(cfg_dir, monkeypatch):
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError
        real(src, dst)

    monkeypatch.setattr(config.os, "replace", flaky)
    monkeypatch.setattr(config.time, "sleep", lambda s: None)
    target = cfg_dir / "x.json"
    config.atomic_write(target, "hi")
    assert target.read_text(encoding="utf-8") == "hi" and len(calls) == 3
    assert [f.name for f in cfg_dir.iterdir()] == ["x.json"]


def test_state_warnings_use_the_progress_stream(cfg_dir, monkeypatch, capsys):
    import io

    out = io.StringIO()
    monkeypatch.setattr(config, "progress_stream", lambda: out)
    (cfg_dir / "state.json").write_text(json.dumps({"jobs": [{"bad": 1}]}), encoding="utf-8")
    State.load()
    assert "damaged job record" in out.getvalue()
    assert capsys.readouterr().err == ""
