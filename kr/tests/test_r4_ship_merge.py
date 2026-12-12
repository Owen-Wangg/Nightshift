"""R4 ship/merge/gitlocal fixes: push of a branch the fork already deleted, Ctrl+C in merge, exact editable match, symlink targets,
probe cache, and the merge result line on all three streaming paths."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_merge import RESULT, _fake_job

from kiro_remote import commands as c
from kiro_remote import gitlocal, ship
from kiro_remote import merge as m
from kiro_remote.merge_remote import drop_stale_editables


def _git(cwd, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                           "-c", "protocol.file.allow=always", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    bare, work = tmp_path / "bare.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(tmp_path, "clone", "-q", str(bare), str(work))
    _git(work, "checkout", "-q", "-B", "main")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-qm", "one")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "push", "-q", "origin", "main:refs/heads/agent/x")
    _git(work, "fetch", "-q", "origin")
    (work / "a.txt").write_text("b\n", encoding="utf-8")
    _git(work, "commit", "-qam", "two")
    return bare, work


def _reject_missing_deletes(bare):
    """What GitHub does: deleting a ref that is already gone is an error, not a warning."""
    hook = bare / "hooks" / "update"
    hook.write_text('#!/bin/sh\nz=0000000000000000000000000000000000000000\n'
                    '[ "$2" = "$z" ] && [ "$3" = "$z" ] && { echo "remote ref does not exist" >&2; exit 1; }\n'
                    'exit 0\n', encoding="utf-8")
    hook.chmod(0o755)


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake server uses a shell hook")


@pytest.fixture(autouse=True)
def _no_probe_left_behind():
    yield
    gitlocal._PROBE.clear()


@posix_only
def test_push_main_survives_a_branch_the_fork_already_deleted(repos):
    bare, work = repos
    _git(bare, "update-ref", "-d", "refs/heads/agent/x")  # the fork auto-deleted the head branch
    _reject_missing_deletes(bare)
    ship._push_main(work, "origin", ["agent/x"])
    assert _git(bare, "rev-parse", "refs/heads/main").strip() == _git(work, "rev-parse", "HEAD").strip()


@posix_only
def test_delete_merged_counts_an_already_deleted_branch_as_gone(repos):
    bare, work = repos
    _git(bare, "update-ref", "-d", "refs/heads/agent/x")
    _reject_missing_deletes(bare)
    deleted, kept = ship.delete_merged(work, "origin", ["agent/x"], prefetched=("main", ["agent/x"]), push_main=True)
    assert deleted == ["agent/x"] and kept == []
    assert _git(bare, "rev-parse", "refs/heads/main").strip() == _git(work, "rev-parse", "HEAD").strip()


def test_delete_merged_still_deletes_a_live_branch(repos):
    bare, work = repos
    deleted, _ = ship.delete_merged(work, "origin", ["agent/x"], prefetched=("main", ["agent/x"]), push_main=True)
    assert deleted == ["agent/x"]
    assert "agent/x" not in _git(bare, "branch", "--list", "agent/x")


def test_cmd_merge_returns_130_when_the_streamed_import_was_interrupted(monkeypatch, capsys):
    ctx, _ = _fake_job(monkeypatch, "")
    followed = []

    def interrupted_import(*a, **k):
        c._ONESHELL.get().interrupted = True

    monkeypatch.setattr(c, "_import_changes", interrupted_import)
    monkeypatch.setattr(c, "follow", lambda *a, **k: followed.append(1) or "0")
    assert m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", None, False, None) == 130
    assert not followed and "still running" in capsys.readouterr().err


def _venv_with(tmp_path, names):
    site = tmp_path / "venv" / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    for name, source in names.items():
        dist = site / f"{name}-1.0.dist-info"
        dist.mkdir()
        info = {"url": Path(source).as_uri(), "dir_info": {"editable": True}}
        (dist / "direct_url.json").write_text(json.dumps(info), encoding="utf-8")
        (site / f"__editable__.{name}-1.0.pth").write_text(source, encoding="utf-8")
        (site / f"__editable___{name}_1_0_finder.py").write_text("", encoding="utf-8")
    return tmp_path / "venv", site


def test_drop_stale_editables_keeps_a_project_whose_name_contains_the_stale_one(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    venv, site = _venv_with(tmp_path, {"kr": str(tmp_path / "gone"), "pkr_tools": str(live)})
    assert drop_stale_editables(str(venv)) == ["kr"]
    left = {p.name for p in site.iterdir()}
    assert left == {"__editable___pkr_tools_1_0_finder.py", "__editable__.pkr_tools-1.0.pth", "pkr_tools-1.0.dist-info"}


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks and backslash names need POSIX")
def test_snapshot_patch_keeps_a_backslash_in_a_symlink_target(repos):
    import tarfile

    _, work = repos
    _git(work, "config", "core.autocrlf", "false")
    _git(work, "push", "-q", "origin", "main")  # the patch path needs a pushed HEAD
    os.symlink("a\\b", work / "link")
    gitlocal.prime_probe(work, gitlocal.probe(work))
    snap = gitlocal.snapshot_patch(work)
    assert snap is not None
    with tarfile.open(snap.path) as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read().decode("utf-8"))
        names = [n for n in tar.getnames() if n.startswith("files/")]
        assert len(names) == 1
        assert tar.extractfile(names[0]).read() == b"a\\b", manifest


def test_clear_caches_forgets_the_probe():
    gitlocal._PROBE["/x"] = object()  # type: ignore[assignment]
    gitlocal.clear_caches()
    assert "/x" not in gitlocal._PROBE


def _merge_with(monkeypatch, capsys, *, recorded, legacy=False, progress=None):
    if progress:
        monkeypatch.setenv("KR_PROGRESS", progress)
    ctx, started = _fake_job(monkeypatch, "")
    stale = 'KR_MERGE_RESULT {"status":"fake"}\n'
    real = "KR_MERGE_RESULT " + json.dumps(dict(RESULT, status="ok", conflicted=[], pushed=True)) + "\n"

    def imp(*a, **k):
        shell = c._ONESHELL.get()
        if recorded:  # exec-run: the stream carried the stale line, then the connection dropped
            shell.recorded = True
            sys.stdout.write(stale)

    monkeypatch.setattr(c, "_import_changes", imp)
    if legacy:
        def fake_follow(remote, job_id, keep_following=True, reader=None):
            return c.follow_legacy(remote, job_id, keep_following, 0)

        monkeypatch.setattr(c, "follow_legacy", lambda *a, **k: (sys.stdout.write(stale + real), "0")[1])
        monkeypatch.setattr(c, "follow", fake_follow)
    else:
        monkeypatch.setattr(c, "follow", lambda *a, **k: (sys.stdout.write(real), "0")[1])
    out: dict = {}
    code = m.cmd_merge(ctx, ["agent/a"], "main", "agent/integration-x", "make t", False, None, False, out)
    return code, out, started


@pytest.mark.parametrize("kw", [{"recorded": True}, {"recorded": False, "progress": "stdout"},
                                {"recorded": False, "legacy": True}])
def test_cmd_merge_takes_the_last_result_line_on_every_path(monkeypatch, capsys, kw):
    code, out, started = _merge_with(monkeypatch, capsys, **kw)
    assert code == 0 and out["status"] == "ok" and out["pushed"] is True
    assert (kw["recorded"] is False) == bool(started)  # no exec-run: the start call ran
