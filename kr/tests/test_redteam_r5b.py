"""Red-team regressions for the kr exec snapshot secret filter (r5b)."""

from __future__ import annotations

import pytest

from kiro_remote import gitlocal


def _aws_key() -> bytes:
    return b"AKIA" + b"ABCDEFGHIJKLMNOP"  # built at run time, not a literal secret


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_utf16_file_with_a_key_is_not_bundled(tmp_path, encoding):
    (tmp_path / "notes.txt").write_bytes(("key=" + _aws_key().decode() + "\n").encode(encoding))
    assert gitlocal._should_skip(tmp_path, "notes.txt", 1024 * 1024)


def test_binary_file_without_a_key_is_still_bundled(tmp_path):
    (tmp_path / "blob.bin").write_bytes(bytes(range(256)) * 8)
    assert not gitlocal._should_skip(tmp_path, "blob.bin", 1024 * 1024)


@pytest.mark.parametrize("name", ["a\nb.pem", "x\ny.env", ".env.example\n", "id_rsa.pub\n", "k\n.ppk"])
def test_newline_in_a_name_does_not_hide_a_secret_name(name):
    assert gitlocal._SECRET_NAME.match(name) and not gitlocal._SECRET_OK.match(name)


@pytest.mark.parametrize("path", [".azure/accessTokens.json", "sub/.vault-token", "gcloud/application_default_credentials.json",
                                  "putty.ppk", ".terraform.d/credentials.tfrc.json"])
def test_more_credential_files_are_not_bundled(tmp_path, path):
    assert gitlocal._should_skip(tmp_path, path, 1024)


@pytest.mark.parametrize("name", [".env.example", "id_rsa.pub", "readme.md"])
def test_ordinary_names_are_still_bundled(tmp_path, name):
    assert not gitlocal._should_skip(tmp_path, name, 1024)
