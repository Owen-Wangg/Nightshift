"""Regression tests for the gitlocal secret filter and the office page token check."""

from __future__ import annotations

import pytest
from test_office import call, s3, server  # noqa: F401 (fixtures)

from kiro_remote.gitlocal import _SECRET_NAME, _SECRET_OK, _should_skip, parse_github


@pytest.mark.parametrize("name", ["prod.env", "app.env", ".envrc", ".pgpass", ".boto", ".s3cfg"])
def test_more_secret_file_names_are_not_bundled(name):
    assert _SECRET_NAME.match(name) and not _SECRET_OK.match(name)


def test_docker_config_dir_is_not_bundled(tmp_path):
    assert _should_skip(tmp_path, ".docker/config.json", 1024)


@pytest.mark.parametrize("name", [".env.example", "environment.py", "envrc.md", "id_rsa.pub"])
def test_ordinary_names_are_still_bundled(name):
    assert not (_SECRET_NAME.match(name) and not _SECRET_OK.match(name))


def test_owner_starting_with_dash_is_rejected():
    assert parse_github("-x/y") is None
    assert parse_github("https://github.com/-x/y") is None
    assert parse_github("a/-y") == ("a", "-y")


def test_stale_query_token_does_not_hide_a_valid_cookie(server):  # noqa: F811
    cookie = {"Cookie": f"kr_office_{server.server_address[1]}=tok"}
    host = f"127.0.0.1:{server.server_address[1]}"
    assert call(server, "/?token=old", cookie, host=host)[0] == 200
    assert call(server, "/?token=old", host=host)[0] == 403
