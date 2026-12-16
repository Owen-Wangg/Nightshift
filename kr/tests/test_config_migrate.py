"""Settings folder resolution, ns migrate and the ns doctor line."""

from __future__ import annotations

import os
import sys

import pytest

from nightshift.config import KrError, config_dir
from nightshift.doctor import settings_folder_line
from nightshift.extras import cmd_migrate


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("KR_CONFIG_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def _legacy(home):
    old = home / ".kiro-remote"
    old.mkdir()
    (old / "config.json").write_text('{"region": "x"}', encoding="utf-8")
    (old / "state.json").write_text("{}", encoding="utf-8")
    (old / "pool.json").write_text("[]", encoding="utf-8")
    return old


def test_resolution_order(home, monkeypatch, tmp_path):
    assert config_dir() == home / ".nightshift"  # neither exists
    old = _legacy(home)
    assert config_dir() == old  # legacy only
    (home / ".nightshift").mkdir()
    assert config_dir() == old  # an empty new folder doesn't hide the legacy config
    (home / ".nightshift" / "config.json").write_text("{}", encoding="utf-8")
    assert config_dir() == home / ".nightshift"  # new wins once it has a config
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path / "x"))
    assert config_dir() == tmp_path / "x"


def test_dry_run_changes_nothing(home, capsys):
    _legacy(home)
    assert cmd_migrate(False) == 0
    err = capsys.readouterr().err
    assert "would copy" in err and "config.json" in err and "No AWS calls" in err
    assert not (home / ".nightshift").exists()
    assert not (home / ".kiro-remote" / "MIGRATED").exists()


def test_apply_skips_locks_and_bad_and_is_idempotent(home, capsys):
    old = _legacy(home)
    (old / "state.json.lock").write_text("1", encoding="utf-8")
    (old / "config.json.bad").write_text("x", encoding="utf-8")
    assert cmd_migrate(True) == 0
    new = home / ".nightshift"
    assert sorted(p.name for p in new.iterdir()) == ["config.json", "pool.json", "state.json"]
    assert (new / "config.json").read_text(encoding="utf-8") == '{"region": "x"}'
    assert (old / "config.json").exists() and (old / "MIGRATED").exists()
    capsys.readouterr()
    before = {p.name: p.stat().st_mtime_ns for p in list(new.iterdir()) + list(old.iterdir())}
    assert cmd_migrate(True) == 0
    assert "Already migrated" in capsys.readouterr().err
    after = {p.name: p.stat().st_mtime_ns for p in list(new.iterdir()) + list(old.iterdir())}
    assert before == after
    assert config_dir() == new


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_apply_keeps_modes(home):
    old = _legacy(home)
    os.chmod(old / "config.json", 0o600)
    os.chmod(old / "pool.json", 0o640)
    cmd_migrate(True)
    new = home / ".nightshift"
    assert (new / "config.json").stat().st_mode & 0o777 == 0o600
    assert (new / "pool.json").stat().st_mode & 0o777 == 0o640


def test_refuses_on_conflicting_config(home):
    old = _legacy(home)
    new = home / ".nightshift"
    new.mkdir()
    (new / "config.json").write_text('{"region": "other"}', encoding="utf-8")
    for apply in (False, True):
        with pytest.raises(KrError, match="differs"):
            cmd_migrate(apply)
    assert not (new / "state.json").exists()
    assert not (old / "MIGRATED").exists()
    assert (new / "config.json").read_text(encoding="utf-8") == '{"region": "other"}'


def test_identical_config_is_not_a_conflict(home):
    _legacy(home)
    new = home / ".nightshift"
    new.mkdir()
    (new / "config.json").write_text('{"region": "x"}', encoding="utf-8")
    assert cmd_migrate(True) == 0
    assert (new / "state.json").exists()


def test_nothing_to_migrate(home, capsys):
    assert cmd_migrate(True) == 0
    assert "Nothing to migrate" in capsys.readouterr().err
    assert not (home / ".nightshift").exists()


def test_doctor_line(home, monkeypatch, tmp_path):
    assert "Settings folder:" in settings_folder_line() and "migrate" not in settings_folder_line()
    _legacy(home)
    line = settings_folder_line()
    assert str(home / ".kiro-remote") in line and "ns migrate" in line
    (home / ".nightshift").mkdir()
    (home / ".nightshift" / "config.json").write_text("{}", encoding="utf-8")
    assert "migrate" not in settings_folder_line()
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path / "x"))
    assert "migrate" not in settings_folder_line()
