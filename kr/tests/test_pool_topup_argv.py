"""The detached top-up child must get a command line the real CLI parser accepts (live bug: flags before the
subcommand made it fail with `invalid choice: 'dev'`, so the pool was never refilled)."""

from __future__ import annotations

import types

import pytest

from kiro_remote import cli, pool


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))


def test_topup_argv_parses_with_profile_and_region(monkeypatch):
    seen = {}
    monkeypatch.setattr(pool.subprocess, "Popen", lambda argv, **kw: seen.update(argv=argv))
    ctx = types.SimpleNamespace(cfg=types.SimpleNamespace(profile="dev", region="ca-central-1"))
    pool._spawn_topup(ctx, 2)
    argv = seen["argv"]
    assert argv[1:3] == ["-m", "kiro_remote.cli"]
    args = cli._parser().parse_args(argv[3:])
    assert args.command == "pool" and args.profile == "dev" and args.region == "ca-central-1"
    assert "2" in argv[3:6]