"""GitHub remote parsing, fork naming and the kr exec snapshot filter."""

from __future__ import annotations

import subprocess

import pytest

from kiro_remote.gitlocal import detect_repo, parse_github, repo_spec, snapshot_bundle


@pytest.mark.parametrize("url", [
    "ssh://git@github.com:22/a/b.git", "HTTPS://GitHub.com/a/b", "https://github.com/a/b/",
    "https://github.com/a/b.git/", "https://www.github.com/a/b", "https://user@github.com/a/b.git",
    "git@github.com:a/b", "git@github.com:a/b.git", "ssh://git@github.com/a/b.git", "a/b", "a/b.git",
])
def test_valid_github_forms(url):
    assert parse_github(url) == ("a", "b")


@pytest.mark.parametrize("url", [
    "https://gitlab.com/a/b", "https://github.com.evil.com/a/b", "https://github.com@evil.com/a/b",
    "git@gitlab.com:a/b", "https://evilgithub.com/a/b", "ssh://git@bitbucket.org:22/a/b.git", "a", "https://github.com/a",
])
def test_non_github_or_malformed_is_rejected(url):
    assert parse_github(url) is None


def test_repo_spec_uses_a_differently_named_fork():
    assert repo_spec("up", "tool", "me", "tool-fork").fork == "https://github.com/me/tool-fork.git"
    assert repo_spec("up", "tool", "me").fork == "https://github.com/me/tool.git"


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"],
                        "HOME": str(root)})


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("a")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_detect_repo_prefers_fork_remote_with_other_name(repo, capsys):
    git(repo, "remote", "add", "upstream", "https://github.com/up/tool.git")
    git(repo, "remote", "add", "origin", "git@github.com:me/tool-fork.git")
    assert detect_repo("me", repo).fork == "https://github.com/me/tool-fork.git"
    assert "assuming" not in capsys.readouterr().err


def test_detect_repo_says_when_it_assumes_the_fork_name(repo, capsys):
    git(repo, "remote", "add", "origin", "https://github.com/up/tool.git")
    spec = detect_repo("me", repo)
    assert spec.fork == "https://github.com/me/tool.git"
    assert "assuming your fork is me/tool" in capsys.readouterr().err


def bundled_files(root, snap):
    out = subprocess.run(["git", "ls-tree", "-r", "--name-only", snap.commit], cwd=root, capture_output=True,
                         text=True, check=True).stdout
    return set(out.split())


def test_snapshot_skips_secret_names_and_big_files_but_keeps_the_rest(repo, capsys):
    for name in (".env", ".env.local", "server.pem", "my.key", "id_rsa", "id_rsa.pub", "credentials.json",
                 ".npmrc", ".pypirc"):
        (repo / name).write_text("secret")
    (repo / ".env.example").write_text("X=")
    (repo / "notes.txt").write_text("hello")
    (repo / "big.bin").write_bytes(b"x" * 2048)
    (repo / "sub").mkdir()
    (repo / "sub" / ".env").write_text("secret")
    snap = snapshot_bundle(repo, "history", max_untracked_bytes=1024)
    try:
        files = bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert files == {"a.txt", ".env.example", "notes.txt"}
    assert len(snap.skipped) == 11
    err = capsys.readouterr().err
    assert err.count("not sending 11 untracked") == 1


def test_snapshot_keeps_tracked_files_even_with_secret_names(repo):
    (repo / ".env").write_text("tracked")
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", "env")
    (repo / ".env").write_text("changed")
    snap = snapshot_bundle(repo, "history")
    try:
        assert ".env" in bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert not snap.skipped


def test_snapshot_skips_staged_secrets_and_more_credential_names(repo):
    for name in (".env", "id_ed25519", ".git-credentials", ".netrc", "deploy.p12", "terraform.tfstate"):
        (repo / name).write_text("secret")
    git(repo, "add", "-f", ".")
    snap = snapshot_bundle(repo, "history")
    try:
        files = bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert files == {"a.txt"}
    assert len(snap.skipped) == 6


def test_snapshot_never_stores_skipped_files_in_the_object_store(repo):
    (repo / ".env").write_text("super-secret-value")
    (repo / "ok.txt").write_text("fine")
    snap = snapshot_bundle(repo, "history")
    snap.path.unlink()
    blob = subprocess.run(["git", "hash-object", ".env"], cwd=repo, capture_output=True, text=True,
                          check=True).stdout.strip()
    assert subprocess.run(["git", "cat-file", "-e", blob], cwd=repo, capture_output=True, check=False).returncode != 0


def test_snapshot_bundle_is_private(repo):
    snap = snapshot_bundle(repo, "history")
    try:
        assert snap.path.stat().st_mode & 0o077 == 0
    finally:
        snap.path.unlink()


def test_snapshot_ignores_gpgsign_config(repo):
    git(repo, "config", "commit.gpgsign", "true")
    git(repo, "config", "gpg.program", "/nonexistent")
    snap = snapshot_bundle(repo, "history")
    snap.path.unlink()
    assert snap.commit
