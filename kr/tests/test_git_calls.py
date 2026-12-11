"""How many git processes kr starts on the client (each costs 0.2 to 0.5 s on Windows) and what they send.

Clean tree whose HEAD is on GitHub: the commit id alone, no bundle. Dirty tree: the same bundle as before, built
with fewer commands. kr run start: one git call.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading

import pytest
from test_commands import ctx, use_remote  # noqa: F401  (fixtures and helpers)
from test_durable_results import load_kr_remote  # noqa: F401  (fixture kr_remote)
from test_exec_one_shell import IMPORT_OK, START_OK, OneShellRemote, stream

from kiro_remote import commands as c
from kiro_remote import gitlocal

REAL_CLEAN_COMMIT = c._clean_commit  # tests/conftest.py replaces it for every test; the tests here put it back
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")
END = "__KR_END__ 0 0\n"
SECRET_KEY = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\n"


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=str(repo),
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with origin on GitHub, one commit, and a remote-tracking branch holding it."""
    # Same git config for building the repo and for kr's own git calls: the CI Windows image has a system config
    # (autocrlf, fscache) that made a fresh commit look modified once GIT_CONFIG_NOSYSTEM was set after it.
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "work" / "proj"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", "https://github.com/jane/proj.git")
    (root / "a.txt").write_text("one\n")
    (root / "b.txt").write_text("two\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "first")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    monkeypatch.chdir(root)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(c, "_clean_commit", REAL_CLEAN_COMMIT)
    gitlocal.clear_caches()
    return root


@pytest.fixture
def git_calls(monkeypatch):
    """Every `git ...` process started through subprocess.run, from any thread."""
    calls: list[list[str]] = []
    lock = threading.Lock()
    real = subprocess.run

    def counting(args, *a, **kw):
        if isinstance(args, (list, tuple)) and args and args[0] == "git":
            with lock:
                calls.append(list(args))
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", counting)
    return calls


class FakeS3:
    def __init__(self, tmp_path):
        self.dir = tmp_path / "uploads"
        self.dir.mkdir()
        self.keys: list[str] = []

    def upload_file(self, path, bucket, key):
        self.keys.append(key)
        shutil.copyfile(path, self.dir / "latest.bundle")


@pytest.fixture
def s3(ctx, monkeypatch, tmp_path):  # noqa: F811
    fake = FakeS3(tmp_path)
    monkeypatch.setattr(ctx, "s3", lambda: fake)
    c._NO_EXEC_RUN.clear()
    c._NO_COMMIT_SPEC.clear()
    return fake


def ok_stream():
    return [stream(IMPORT_OK + "\n", START_OK + "\n", END)]


def run_exec(ctx, monkeypatch, remote, history=False):  # noqa: F811
    use_remote(ctx, monkeypatch, remote)
    return c.cmd_exec(ctx, "true", False, history, [], False)


def bundle_files(repo, s3, stdin) -> list[str]:
    """The files in the snapshot commit that was uploaded."""
    ref = json.loads(stdin)["bundle"]["ref"]
    git(repo, "fetch", "-q", str(s3.dir / "latest.bundle"), f"+{ref}:refs/test/snap")
    return git(repo, "ls-tree", "-r", "--name-only", "refs/test/snap").splitlines()


# ------------------------------------------------------------------ clean tree: the commit id alone


def test_clean_pushed_tree_sends_only_the_commit_id(repo, ctx, s3, monkeypatch, git_calls):  # noqa: F811
    remote = OneShellRemote(exec_output=ok_stream())
    assert run_exec(ctx, monkeypatch, remote) == 0
    used = list(git_calls)  # the helper below starts git too
    body = json.loads(remote.stdin[0])
    assert body["bundle"] == {"commit": git(repo, "rev-parse", "HEAD")}, gitlocal.read_state(repo)
    assert s3.keys == []
    assert not any(call[1] == "bundle" for call in used)
    assert len(used) <= 3, used  # config (remotes), status, for-each-ref --contains


def test_unpushed_head_still_uses_a_bundle(repo, ctx, s3, monkeypatch):  # noqa: F811
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "local only")
    remote = OneShellRemote(exec_output=ok_stream())
    assert run_exec(ctx, monkeypatch, remote) == 0
    assert "key" in json.loads(remote.stdin[0])["bundle"] and len(s3.keys) == 1


def test_history_flag_always_bundles(repo, ctx, s3, monkeypatch):  # noqa: F811
    remote = OneShellRemote(exec_output=ok_stream())
    assert run_exec(ctx, monkeypatch, remote, history=True) == 0
    assert "key" in json.loads(remote.stdin[0])["bundle"] and len(s3.keys) == 1


def test_older_image_rejects_the_commit_spec_and_gets_the_bundle(repo, ctx, s3, monkeypatch):  # noqa: F811
    old = json.dumps({"ok": False, "reason": "invalid-spec",
                      "error": "bundle ref must be a refs/kr/ name of letters, digits and ._/- only, got None"})

    class Remote(OneShellRemote):
        def run(self, command, on_text=None, stdin=None, **kw):
            self.exec_output = [old + "\n"] if not getattr(self, "seen_old", False) else ok_stream()
            self.seen_old = True
            return super().run(command, on_text=on_text, stdin=stdin, **kw)

    remote = use_remote(ctx, monkeypatch, Remote())
    assert c.cmd_exec(ctx, "true", False, False, [], False) == 0
    bundles = [json.loads(body)["bundle"] for body in remote.stdin]
    assert bundles[0] == {"commit": git(repo, "rev-parse", "HEAD")}
    assert "key" in bundles[1] and "commit" not in bundles[1]
    assert len(s3.keys) == 1 and len(ctx.state.jobs) == 1
    # remembered for the session: the next exec goes straight to the bundle
    remote.exec_output = ok_stream()
    remote.commands.clear()
    remote.stdin.clear()
    remote.exec_output = ok_stream()
    assert c.cmd_exec(ctx, "true", False, False, [], False) == 0
    assert all("commit" not in json.loads(body)["bundle"] for body in remote.stdin)


def test_a_commit_the_runtime_cannot_fetch_falls_back_to_the_bundle(repo, ctx, s3, monkeypatch):  # noqa: F811
    missing = json.dumps({"ok": False, "reason": "missing-commit", "detail": "commit x is not on GitHub"})

    class Remote(OneShellRemote):
        def run(self, command, on_text=None, stdin=None, **kw):
            self.exec_output = [missing + "\n"] if not self.commands else ok_stream()
            return super().run(command, on_text=on_text, stdin=stdin, **kw)

    remote = use_remote(ctx, monkeypatch, Remote())
    assert c.cmd_exec(ctx, "true", False, False, [], False) == 0
    assert "commit" in json.loads(remote.stdin[0])["bundle"] and "key" in json.loads(remote.stdin[1])["bundle"]
    assert c._NO_COMMIT_SPEC == set()  # a runtime that understood the spec is not marked old


def test_older_image_without_exec_run_gets_the_bundle_through_import_bundle(repo, ctx, s3, monkeypatch):  # noqa: F811
    old = json.dumps({"ok": False, "reason": "invalid-spec", "error": "bundle ref must be a refs/kr/ name"})
    monkeypatch.setattr(c, "follow", lambda remote, job_id: "0")
    remote = OneShellRemote(old_image=True, run_replies=[(0, old), (0, IMPORT_OK)], json_replies=[{"ok": True}])
    use_remote(ctx, monkeypatch, remote)
    assert c.cmd_exec(ctx, "true", False, False, [], False) == 0
    assert [cmd.split()[1] for cmd in remote.commands] == ["exec-run", "import-bundle", "import-bundle", "start"]
    assert len(s3.keys) == 1


# ------------------------------------------------------------------ dirty tree: the same bundle, fewer commands


def make_dirty(repo):
    (repo / "a.txt").write_text("changed\n")                  # tracked, modified
    (repo / "b.txt").unlink()                                 # tracked, deleted
    (repo / "new.txt").write_text("fresh\n")                  # untracked, sent
    (repo / "sub").mkdir()
    (repo / "sub" / "deep.txt").write_text("deep\n")          # untracked in a folder, sent
    (repo / ".env").write_text("TOKEN=1\n")                   # untracked secret name, not sent
    (repo / "leak.txt").write_text(SECRET_KEY)                # untracked secret content, not sent
    (repo / "staged.pem").write_text("x\n")                   # staged secret, not sent
    git(repo, "add", "staged.pem")
    (repo / "ignored.log").write_text("x\n")
    (repo / ".gitignore").write_text("*.log\n")


def test_dirty_tree_uploads_the_same_files_and_skips_the_same_secrets(repo, ctx, s3, monkeypatch, capsys):  # noqa: F811
    make_dirty(repo)
    remote = OneShellRemote(exec_output=ok_stream())
    assert run_exec(ctx, monkeypatch, remote) == 0
    body = json.loads(remote.stdin[0])["bundle"]
    assert "key" in body and "commit" not in body
    assert sorted(bundle_files(repo, s3, remote.stdin[0])) == [".gitignore", "a.txt", "new.txt", "sub/deep.txt"]
    err = capsys.readouterr().err
    assert "not sending 3 untracked file(s)" in err
    for name in (".env", "leak.txt", "staged.pem"):
        assert name in err
    assert git(repo, "for-each-ref", "refs/kr") == ""  # the temporary ref is gone when exec returns
    assert git(repo, "status", "--porcelain=v1", "--untracked-files=all").count("\n") == 7  # your tree is untouched


def test_dirty_exec_runs_at_most_nine_git_commands(repo, ctx, s3, monkeypatch, git_calls):  # noqa: F811
    make_dirty(repo)
    git_calls.clear()  # count only kr's own commands, not the ones that set the tree up
    remote = OneShellRemote(exec_output=ok_stream())
    assert run_exec(ctx, monkeypatch, remote) == 0
    assert len(git_calls) <= 9, [call[1] for call in git_calls]


def test_a_warning_names_a_modified_tracked_secret(repo, capsys):
    (repo / "credentials.json").write_text("{}\n")
    git(repo, "add", "credentials.json")
    git(repo, "commit", "-q", "-m", "oops")
    (repo / "credentials.json").write_text('{"a": 1}\n')
    snap = gitlocal.snapshot_bundle(repo, "history")
    snap.path.unlink()
    assert "warning: tracked file credentials.json looks like a secret" in capsys.readouterr().err


def test_the_cleanup_runs_after_the_bundle_exists_and_is_joined(repo):
    (repo / "a.txt").write_text("changed\n")
    with gitlocal.deferred_cleanup():
        snap = gitlocal.snapshot_bundle(repo, "changes")
        assert snap.path.exists()
    snap.path.unlink()
    assert git(repo, "for-each-ref", "refs/kr") == ""


def test_stale_snapshot_refs_of_a_killed_run_are_still_swept(repo):
    old = subprocess.run(["git", "commit-tree", "HEAD^{tree}", "-m", "old"], cwd=str(repo), capture_output=True,
                         text=True, check=True,
                         env={**os.environ, "GIT_COMMITTER_DATE": "2001-01-01T00:00:00",
                              "GIT_AUTHOR_DATE": "2001-01-01T00:00:00", "GIT_AUTHOR_NAME": "t",
                              "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                              "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()
    git(repo, "update-ref", "refs/kr/exec-stale", old)
    (repo / "a.txt").write_text("changed\n")
    gitlocal.snapshot_bundle(repo, "history").path.unlink()
    assert git(repo, "for-each-ref", "--format=%(refname)", "refs/kr") == ""


def test_a_tree_without_remote_branches_is_reported_as_history(tmp_path, monkeypatch):
    root = tmp_path / "solo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "f.txt").write_text("x\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "one")
    (root / "f.txt").write_text("y\n")
    snap = gitlocal.snapshot_bundle(root, "changes")
    assert snap.kind == "history" and snap.self_contained
    snap.path.unlink()


def test_a_shallow_clone_without_remote_branches_falls_to_files(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    (source / "f.txt").write_text("x\n")
    git(source, "add", ".")
    git(source, "commit", "-q", "-m", "one")
    (source / "f.txt").write_text("y\n")
    git(source, "commit", "-q", "-am", "two")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{source}", str(clone)], check=True)
    git(clone, "remote", "remove", "origin")
    (clone / "f.txt").write_text("z\n")
    snap = gitlocal.snapshot_bundle(clone, "changes")
    assert snap.kind == "files"
    snap.path.unlink()


# ------------------------------------------------------------------ repo detection and remotes


def test_repo_detection_and_remotes_cost_one_git_call_per_process(repo, git_calls):
    git_calls.clear()
    first = gitlocal.detect_repo("jane")
    second = gitlocal.detect_repo("jane")
    urls = gitlocal.github_remote_urls(gitlocal.repo_root())
    assert first.slug == second.slug == "jane/proj" and urls == ["https://github.com/jane/proj.git"]
    assert [call[1] for call in git_calls] == ["config"]


def test_the_remote_cache_notices_a_changed_config(repo, git_calls):
    assert list(gitlocal.remotes(repo)) == ["origin"]
    git(repo, "remote", "add", "fork", "https://github.com/me/proj.git")
    assert list(gitlocal.remotes(repo)) == ["fork", "origin"]


def test_repo_root_works_from_a_subfolder_without_git(repo, git_calls, monkeypatch):
    (repo / "pkg").mkdir()
    monkeypatch.chdir(repo / "pkg")
    assert gitlocal.repo_root().resolve() == repo.resolve()
    assert git_calls == []


def test_repo_root_outside_a_repository_still_asks_git_and_keeps_the_message(tmp_path, monkeypatch):
    from kiro_remote.config import KrError

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(KrError, match="This isn't a git repository. Run kr from inside one."):
        gitlocal.repo_root()


def test_repo_root_in_a_linked_worktree(repo, tmp_path, git_calls):
    other = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(other), "-b", "side")
    assert gitlocal.repo_root(other).resolve() == other.resolve()
    assert gitlocal.read_state(other).clean
    snap_state = gitlocal.snapshot_bundle(other, "changes")
    snap_state.path.unlink()


def test_kr_run_start_needs_at_most_two_git_calls(repo, ctx, git_calls):  # noqa: F811
    git_calls.clear()
    spec = c.resolve_repo(ctx, None)
    assert spec.slug == "jane/proj"
    assert len(git_calls) <= 2, git_calls


def test_explicit_repo_needs_no_git_call(repo, ctx, git_calls):  # noqa: F811
    assert c.resolve_repo(ctx, "o/r").slug == "o/r"
    assert git_calls == []


def test_status_parser_reads_head_changes_and_untracked_files(repo):
    (repo / "a.txt").write_text("c\n")
    (repo / "b.txt").unlink()
    (repo / "n w.txt").write_text("x\n")
    state = gitlocal.read_state(repo)
    assert state.head == git(repo, "rev-parse", "HEAD")
    assert sorted((xy, path) for xy, _, path in state.changed) == [(".D", "b.txt"), (".M", "a.txt")][::-1] \
        or sorted((xy, path) for xy, _, path in state.changed) == [(".D", "b.txt"), (".M", "a.txt")]
    assert state.untracked == ["n w.txt"] and not state.clean


# ------------------------------------------------------------------ the runtime side


@linux_only
def test_runtime_imports_a_commit_that_the_cache_has(kr_remote, tmp_path, monkeypatch):
    cache = tmp_path / "cache.git"
    work = tmp_path / "w"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    (work / "f").write_text("x\n")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "one")
    commit = git(work, "rev-parse", "HEAD")
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(cache)], check=True)
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda slug, repos, log: cache)
    monkeypatch.setattr(kr_remote, "allow_job_repos", lambda remotes, log: None)
    result = kr_remote.import_bundle("j20260101-000000-abcdef", {
        "repo": {"slug": "o/r", "remotes": []}, "bundle": {"commit": commit}})
    assert result["ok"] is True and result["commit"] == commit
    assert git(cache, "rev-parse", "refs/kr/jobs/j20260101-000000-abcdef") == commit


@linux_only
def test_runtime_reports_a_commit_it_cannot_find(kr_remote, tmp_path, monkeypatch):
    cache = tmp_path / "cache.git"
    subprocess.run(["git", "init", "-q", "--bare", str(cache)], check=True)
    monkeypatch.setattr(kr_remote, "ensure_cache", lambda slug, repos, log: cache)
    monkeypatch.setattr(kr_remote, "allow_job_repos", lambda remotes, log: None)
    result = kr_remote.import_bundle("j20260101-000000-abcdef", {
        "repo": {"slug": "o/r", "remotes": []}, "bundle": {"commit": "a" * 40}})
    assert result["ok"] is False and result["reason"] == "missing-commit"


@linux_only
@pytest.mark.parametrize("bad", ["--upload-pack=x", "HEAD", "abc", "A" * 40, 7])
def test_runtime_refuses_anything_but_a_full_commit_id(kr_remote, bad):
    with pytest.raises(kr_remote.JobError, match="full lowercase hex commit id"):
        kr_remote.import_bundle("j20260101-000000-abcdef", {
            "repo": {"slug": "o/r", "remotes": []}, "bundle": {"commit": bad}})
