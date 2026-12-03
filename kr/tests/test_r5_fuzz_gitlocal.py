"""Fuzz and property tests for gitlocal (URL parsing, remotes, snapshot filter) and fetch path handling."""

from __future__ import annotations

import random
import string
import subprocess
import sys
from pathlib import Path

import pytest

from kiro_remote import gitlocal
from kiro_remote.commands import _normalize_fetch_path
from kiro_remote.config import KrError


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="surrogateescape").stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git("init", "-q", cwd=root)
    git("config", "user.email", "a@b.c", cwd=root)
    git("config", "user.name", "n", cwd=root)
    (root / "a.txt").write_text("a")
    git("add", "a.txt", cwd=root)
    git("commit", "-qm", "init", cwd=root)
    return root


def snap_files(root, **kw):
    snap = gitlocal.snapshot_bundle(root, kind="history", **kw)
    names = git("ls-tree", "-r", "--name-only", "-z", snap.commit, cwd=root).split("\0")
    return snap, {n for n in names if n}


# ---------------------------------------------------------------- parse_github

def test_parse_github_shapes():
    ok = {
        "https://github.com/o/n.git/": ("o", "n"),
        "https://github.com/o/n\n": ("o", "n"),
        "https://GitHub.com:443/o/n": ("o", "n"),
        "https://u:p@github.com/o/n": ("o", "n"),
        "git@github.com:o/n/": ("o", "n"),
        "ssh://git@github.com:22/o/n.git": ("o", "n"),
        "o/n.git": ("o", "n"),
    }
    for url, want in ok.items():
        assert gitlocal.parse_github(url) == want, url
    for url in ["https://github.com/o/n#x", "https://github.com//o/n", "http://evil.com/github.com/o/n",
                "https://github.com/o/..", "https://github.com/o/.git", "https://github.com/-x/n",
                "https://github.com.evil.com/o/n", "https://evil.com/x@github.com/o/n", "o/n/extra",
                "https://github.com/o/n?x=1", "https://github.com/o/ñ", "", "C:/a/b"]:
        assert gitlocal.parse_github(url) is None, url


def test_parse_github_fuzz_never_raises_and_is_sane():
    rng = random.Random(5)
    alphabet = string.ascii_letters + string.digits + "/:@.-_ \t\n\\?#%ñ\u0663"
    for _ in range(3000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        got = gitlocal.parse_github(text)
        if got:
            owner, name = got
            assert owner and name and "/" not in owner + name and not owner.startswith("-")
            assert gitlocal.parse_github(gitlocal.https_url(owner, name)) == got


# ---------------------------------------------------------------- remotes

def test_remotes_name_with_space(repo):
    git("config", "remote.my remote.url", "https://github.com/o/m.git", cwd=repo)
    git("config", "remote.a.b.url", "git@github.com:o/c", cwd=repo)
    assert gitlocal.remotes(repo) == {"a.b": "git@github.com:o/c", "my remote": "https://github.com/o/m.git"}


def test_remotes_ignores_pushurl_and_empty(repo):
    git("config", "remote.x.pushurl", "https://github.com/o/p.git", cwd=repo)
    git("config", "remote.y.url", "", cwd=repo)
    git("config", "remote.z.url", "https://github.com/o/z.git", cwd=repo)
    assert gitlocal.remotes(repo) == {"z": "https://github.com/o/z.git"}


# ---------------------------------------------------------------- secret filter

@pytest.mark.parametrize("rel", [
    ".env", "a/b/.ENV", "x/prod.env", "deep/.aws/config", "deep/.SSH/known", "k/ID_RSA", "k/id_ed25519_work",
    "ſecrets.json", "a/.docker/config.json", "a/.DOCKER/Config.JSON", "t/terraform.tfstate.backup",
])
def test_secret_names_skipped(rel):
    assert gitlocal._should_skip(Path("/nonexistent"), rel, 10**6)


@pytest.mark.parametrize("rel", [".env.example", "a/.ENV.SAMPLE", "id_rsa.pub", "k/ID_RSA.PUB", "README.md",
                                 "a/.docker/other.json", "src/ключ.txt", "envfile", "my.environment"])
def test_ordinary_names_kept(rel):
    assert not gitlocal._should_skip(Path("/nonexistent"), rel, 10**6)


def test_content_scan_boundaries(tmp_path):
    key = b"-----BEGIN RSA PRIVATE KEY-----\n"
    limit = gitlocal.MAX_UNTRACKED_BYTES
    # Files above the per-file untracked limit are not read here (they are skipped by size).
    for size, expect in [(limit, True), (limit + 1, False)]:
        f = tmp_path / f"f{size}"
        f.write_bytes(key + b"x" * (size - len(key)))
        assert gitlocal._has_secret_content(f) is expect
    f = tmp_path / "edge"
    f.write_bytes(b"x" * (limit - len(key)) + key)
    assert gitlocal._has_secret_content(f) is True
    # Binary files are scanned too: a NUL anywhere no longer hides a key.
    f.write_bytes(b"\0" + key)
    assert gitlocal._has_secret_content(f) is True
    f.write_bytes(b"x" * 8191 + b"\0" + key)
    assert gitlocal._has_secret_content(f) is True


@pytest.mark.parametrize("data,expect", [
    (b"-----BEGIN PRIVATE KEY-----", True),
    (b"-----BEGIN OPENSSH PRIVATE KEY-----", True),
    (b"-----BEGIN PGP PRIVATE KEY BLOCK-----", True),
    (b"-----BEGIN PUBLIC KEY-----", False),
    (b"-----BEGIN PGP PUBLIC KEY BLOCK-----", False),
    (b"x=AKIAABCDEFGHIJKLMNOP\n", True),
    (b"x=ASIAABCDEFGHIJKLMNOP", True),
    (b"xAKIAABCDEFGHIJKLMNOP", False),
    (b"AKIAABCDEFGHIJKLMNOPQ", False),
    (b"akiaabcdefghijklmnop", False),
])
def test_content_patterns(tmp_path, data, expect):
    f = tmp_path / "f"
    f.write_bytes(data)
    assert gitlocal._has_secret_content(f) is expect


def test_content_scan_missing_symlink_dir(tmp_path):
    assert gitlocal._has_secret_content(tmp_path / "gone") is False
    (tmp_path / "t").write_bytes(b"-----BEGIN PRIVATE KEY-----")
    (tmp_path / "ln").symlink_to(tmp_path / "t")
    assert gitlocal._has_secret_content(tmp_path / "ln") is False
    assert gitlocal._has_secret_content(tmp_path) is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="non-UTF-8 file names are a POSIX thing")
def test_snapshot_with_non_utf8_and_odd_names(repo):
    (repo / b"bad\xff.txt".decode("utf-8", "surrogateescape")).write_text("hi")
    (repo / "sp ace [x]*.txt").write_text("glob")
    (repo / "ünï").mkdir()
    (repo / "ünï" / ".ENV").write_text("S=1")
    (repo / "ünï" / "ok.txt").write_text("ok")
    (repo / "sub").mkdir()
    (repo / "sub" / "key.PEM").write_text("x")
    _snap, names = snap_files(repo)
    assert "sp ace [x]*.txt" in names and "ünï/ok.txt" in names
    assert not any(n.lower().endswith((".env", ".pem")) for n in names)
    assert len([n for n in names if n.startswith("bad")]) == 1


def test_snapshot_staged_secret_and_content_secret_dropped(repo):
    (repo / "staged.cfg").write_text("-----BEGIN EC PRIVATE KEY-----\n")
    git("add", "staged.cfg", cwd=repo)
    (repo / "notes.txt").write_text("id AKIAABCDEFGHIJKLMNOP")
    (repo / "pgp.txt").write_text("-----BEGIN PGP PRIVATE KEY BLOCK-----\n")
    (repo / "fine.txt").write_text("fine")
    snap, names = snap_files(repo)
    assert names == {"a.txt", "fine.txt"}
    assert sorted(snap.skipped) == ["notes.txt", "pgp.txt", "staged.cfg"]


def test_snapshot_size_limits(repo):
    (repo / "big.txt").write_bytes(b"x" * 101)
    (repo / "small.txt").write_bytes(b"x" * 100)
    _, names = snap_files(repo, max_untracked_bytes=100)
    assert "small.txt" in names and "big.txt" not in names


def test_snapshot_racy_same_size_edit(repo):
    """A same-size edit made right after the index was written must still be in the snapshot."""
    for i in range(5):
        (repo / "a.txt").write_text("1")
        git("add", "a.txt", cwd=repo)
        (repo / "a.txt").write_text(str(2 + i))
        snap = gitlocal.snapshot_bundle(repo, kind="history")
        assert git("show", f"{snap.commit}:a.txt", cwd=repo) == str(2 + i)


# ---------------------------------------------------------------- fetch path handling

def test_normalize_fetch_path_cases():
    n = _normalize_fetch_path
    assert n("C:/Program Files/Git/mnt/s3files/x") == "/mnt/s3files/x"
    assert n("C:\\Program Files\\Git\\mnt\\x") == "/mnt/x"
    assert n("C:/Program Files (x86)/Git/tmp/a b") == "/tmp/a b"
    assert n("C:/Users/me/AppData/Local/Programs/Git/mnt/x") == "/mnt/x"
    assert n("dir\\file.txt") == "dir/file.txt"
    assert n("dir/we\\ird") == "dir/we\\ird"
    assert n("/abs/p") == "/abs/p" and n("rel/p") == "rel/p"
    for bad in ["C:\\x", "d:/x", "\\\\srv\\share\\f", "C:/Program Files/Git"]:
        with pytest.raises(KrError):
            n(bad)


def test_normalize_fetch_path_idempotent_fuzz():
    rng = random.Random(7)
    alphabet = "abC:/\\ ._-~Git"
    seen = 0
    for _ in range(5000):
        p = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 20)))
        try:
            once = _normalize_fetch_path(p)
        except KrError:
            continue
        seen += 1
        assert _normalize_fetch_path(once) == once, p
    assert seen > 100
