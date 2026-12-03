"""GitHub remote parsing, fork naming and the kr exec snapshot filter."""

from __future__ import annotations

import os
import subprocess
import sys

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
    assert files == {"a.txt", ".env.example", "notes.txt", "id_rsa.pub"}  # a public key is not a secret
    assert len(snap.skipped) == 10
    err = capsys.readouterr().err
    assert err.count("not sending 10 untracked") == 1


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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX file modes")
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


def test_secret_patterns_cover_more_names_and_spare_source_files(repo):
    secret = ["key.p8", "a.gpg", "b.asc", "prod.auto.tfvars", "x.tfvars.json", "kubeconfig", ".dockercfg",
              "secrets.yaml", "service-account-prod.json", ".aws/config", ".ssh/known", "deep/.gnupg/x"]
    fine = ["credentials.py", "credentials.test.ts", "id_rsa.pub", "keys.md"]
    for name in secret + fine:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x")
    snap = snapshot_bundle(repo, "history")
    try:
        files = bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert files == {"a.txt", *fine}
    assert sorted(snap.skipped) == sorted(secret)


def test_snapshot_caps_total_untracked_size(repo):
    for i in range(5):
        (repo / f"f{i}.bin").write_bytes(b"x" * 600)
    snap = snapshot_bundle(repo, "history", max_untracked_bytes=1000, max_untracked_total=1500)
    try:
        files = bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert len(files - {"a.txt"}) == 2
    assert len(snap.skipped) == 3


def test_snapshot_leaves_out_nested_repositories(repo, capsys):
    nested = repo / "vendor" / "lib"
    nested.mkdir(parents=True)
    git(nested, "init", "-q")
    (nested / "x.txt").write_text("x")
    snap = snapshot_bundle(repo, "history")
    try:
        files = bundled_files(repo, snap)
    finally:
        snap.path.unlink()
    assert files == {"a.txt"}
    assert snap.skipped == ["vendor/lib/"]


def test_snapshot_warns_about_dirty_submodule(repo, tmp_path_factory, capsys):
    sub = tmp_path_factory.mktemp("sub")
    git(sub, "init", "-q")
    (sub / "s.txt").write_text("s")
    git(sub, "add", ".")
    git(sub, "commit", "-qm", "s")
    subprocess.run(["git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "mod"],
                   cwd=repo, check=True, capture_output=True)
    git(repo, "commit", "-qm", "sub")
    (repo / "mod" / "s.txt").write_text("changed")
    snap = snapshot_bundle(repo, "history")
    snap.path.unlink()
    assert snap.notes == ["submodule mod has uncommitted changes that are not sent"]
    assert "submodule mod has uncommitted" in capsys.readouterr().err


def test_snapshot_sweeps_stale_snapshot_refs_only(repo):
    old = subprocess.run(["git", "commit-tree", "HEAD^{tree}", "-m", "old"], cwd=repo, capture_output=True,
                         text=True, check=True,
                         env={**os.environ, "GIT_COMMITTER_DATE": "2001-01-01T00:00:00",
                              "GIT_AUTHOR_DATE": "2001-01-01T00:00:00",
                              # CI runners have no global git identity, and commit-tree needs one.
                              "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}).stdout.strip()
    git(repo, "update-ref", "refs/kr/exec-stale", old)
    git(repo, "update-ref", "refs/kr/exec-fresh", "HEAD")
    snapshot_bundle(repo, "history").path.unlink()
    refs = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/kr"], cwd=repo,
                          capture_output=True, text=True, check=True).stdout.split()
    assert refs == ["refs/kr/exec-fresh"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX file modes")
def test_snapshot_bundle_is_never_created_readable_by_others(repo, monkeypatch):
    """The bundle must be private from the moment git creates it, not after a later chmod."""
    from kiro_remote import gitlocal
    seen = []
    real = gitlocal._git

    def spy(*args, **kwargs):
        if args and args[0] == "bundle":
            current = os.umask(0)
            os.umask(current)
            seen.append(current)
        return real(*args, **kwargs)

    monkeypatch.setattr(gitlocal, "_git", spy)
    snap = snapshot_bundle(repo, "history")
    snap.path.unlink()
    assert seen and seen[0] & 0o077 == 0o077
