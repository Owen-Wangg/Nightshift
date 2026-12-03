"""Content scan: whole files in overlapping chunks, text and binary."""

from __future__ import annotations

import os
import subprocess
import time

import pytest

from kiro_remote import gitlocal

# Built at runtime so secret scanners do not flag this file.
KEY = b"AKIA" + b"ABCDEFGHIJKLMNOP"
PEM = b"-----BEGIN RSA " + b"PRIVATE KEY-----"


@pytest.mark.parametrize("secret", [KEY, PEM])
@pytest.mark.parametrize("delta", range(-len(PEM) - 1, 2))
def test_match_across_chunk_boundary(tmp_path, secret, delta):
    f = tmp_path / "f.bin"
    f.write_bytes(b"\0" * (gitlocal.SCAN_CHUNK_BYTES + delta) + secret + b"\0" * 100)
    assert gitlocal._has_secret_content(f) is True


def test_match_across_later_boundary_and_utf16(tmp_path):
    chunk = gitlocal.SCAN_CHUNK_BYTES
    f = tmp_path / "f"
    f.write_bytes(b"x" * (2 * chunk + gitlocal.SCAN_OVERLAP_BYTES - 7) + PEM)
    assert gitlocal._has_secret_content(f) is True
    g = tmp_path / "g"
    g.write_bytes(b"\xff\xfe" + ("a" * (chunk // 2 - 10) + PEM.decode() + "\n").encode("utf-16-le"))
    assert gitlocal._has_secret_content(g) is True


def test_random_binary_clean_and_secret_binary_dropped(tmp_path):
    (tmp_path / "r.bin").write_bytes(os.urandom(3 * 1024 * 1024))
    (tmp_path / "k.bin").write_bytes(os.urandom(2 * 1024 * 1024) + b"\n" + KEY)
    assert not gitlocal._should_skip(tmp_path, "r.bin", 10**9)
    assert gitlocal._should_skip(tmp_path, "k.bin", 10**9)


def test_snapshot_names_big_binary_secret_in_skipped(tmp_path):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@x")
    for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True, capture_output=True, env=env)
    (tmp_path / "leak.bin").write_bytes(b"\0" * 3_000_000 + KEY)
    snap = gitlocal.snapshot_bundle(tmp_path, kind="history")
    snap.path.unlink()
    assert snap.skipped == ["leak.bin"]


@pytest.mark.skipif(not os.environ.get("KR_SCAN_SPEED"), reason="timing, run by hand")
def test_scan_speed(tmp_path, monkeypatch):
    monkeypatch.setattr(gitlocal, "MAX_UNTRACKED_BYTES", 10**9)
    for name, data in (("rand", os.urandom(100 * 1024 * 1024)),
                       ("text", (b"hello world, some text line 12345\n" * 3_000_000)[:100 * 1024 * 1024])):
        f = tmp_path / name
        f.write_bytes(data)
        t = time.perf_counter()
        assert gitlocal._has_secret_content(f) is False
        print(name, round(time.perf_counter() - t, 2), "s per 100 MiB")
