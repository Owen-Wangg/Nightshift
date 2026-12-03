"""Regression tests: config files with a byte order mark, deeply nested JSON, region hint, completion words."""

import json

import botocore.exceptions as be
import pytest

from kiro_remote import aws, cli
from kiro_remote.config import Config, KrError, State


@pytest.fixture
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _cfg():
    return Config(None, "us-east-1", "kr", "dev", "gh", "bucket", "arn", "stack")


def test_config_with_bom_loads(cfgdir):
    _cfg().save()
    path = cfgdir / "config.json"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert Config.load().developer == "dev"


def test_config_deeply_nested_json_is_a_kr_error(cfgdir):
    (cfgdir / "config.json").write_text("[" * 200000, encoding="utf-8")
    with pytest.raises(KrError):
        Config.load()


def test_state_with_bom_is_not_set_aside(cfgdir):
    path = cfgdir / "state.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"session": "s" * 40, "session_used": 5.0}).encode())
    assert State.load().session == "s" * 40
    assert path.exists() and not path.with_suffix(".json.bad").exists()


def test_state_deeply_nested_json_is_set_aside(cfgdir):
    path = cfgdir / "state.json"
    path.write_text("[" * 200000, encoding="utf-8")
    assert State.load().jobs == []
    assert path.with_suffix(".json.bad").exists()


def test_region_hint_names_the_variable_botocore_reads():
    hint = aws.login_hint(be.NoRegionError(), None)
    assert "AWS_DEFAULT_REGION" in hint


def test_completion_offers_admin_and_shell_words(capsys):
    assert cli.main(["completion", "bash"]) == 0
    out = capsys.readouterr().out
    admin = next(line for line in out.splitlines() if line.strip().startswith("admin)"))
    assert "deploy-base" in admin and "build-image" in admin
    shells = next(line for line in out.splitlines() if line.strip().startswith("completion)"))
    assert "bash" in shells and "zsh" in shells
