"""R3 laptop side: atomic main push, Ctrl+C latency, patch path vs CRLF/attributes, capped diff, toplevel."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from kiro_remote import aws, gitlocal, ship
from kiro_remote.config import KrError

DET = {"fork": "me/r", "upstream": "o/r", "fork_remote": "origin", "upstream_remote": "upstream"}


def _patch_checks(monkeypatch, **fns):
    defaults = {"detect": lambda root, up: dict(DET), "check_clean": lambda root: None,
                "check_main": lambda root, det: None, "check_base": lambda root, det: None}
    defaults.update(fns)
    for name, fn in defaults.items():
        monkeypatch.setattr(ship, name, fn)


# ---------------------------------------------------------------- atomic push


def test_push_main_is_atomic_and_rejected_main_raises(monkeypatch):
    seen = []

    def fake(args, cwd=None, check=True):
        seen.append(args)
        out = ("To x\n!\trefs/heads/main:refs/heads/main\t[rejected] (fetch first)\n"
               "-\t:refs/heads/agent/a\t[deleted] (ref)\nDone\n")
        return subprocess.CompletedProcess(args, 1, out, "")

    monkeypatch.setattr(ship, "run", fake)
    with pytest.raises(KrError, match="failed"):
        ship._push_main("/r", "origin", ["agent/a"])
    assert "--atomic" in seen[0]


# ---------------------------------------------------------------- Ctrl+C latency


def test_preflight_interrupt_does_not_wait_for_the_wake(monkeypatch):
    release = threading.Event()
    stopped = []

    def clean(root):
        raise KeyboardInterrupt

    _patch_checks(monkeypatch, check_clean=clean)
    start = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            ship.preflight("/r", None, lambda: release.wait(30), lambda: stopped.append(1))
        elapsed = time.monotonic() - start
    finally:
        release.set()
    assert elapsed < 1.5 and stopped == [1]


def test_preflight_keyboard_interrupt_while_waiting_for_checks(monkeypatch):
    gate = threading.Event()
    _patch_checks(monkeypatch, check_clean=lambda root: gate.wait(30))
    real = ship.wait_polling
    calls = []

    def interrupted(futures, poll=0.2):
        calls.append(1)
        raise KeyboardInterrupt

    monkeypatch.setattr(ship, "wait_polling", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            ship.preflight("/r", None)
    finally:
        gate.set()
        monkeypatch.setattr(ship, "wait_polling", real)
    assert calls


def test_parallel_map_waits_in_short_slices(monkeypatch):
    slices = []
    real = aws.wait_polling

    def spy(futures, poll=aws.INTERRUPT_POLL_SECONDS):
        slices.append(poll)
        return real(futures, 0.01)

    monkeypatch.setattr(aws, "wait_polling", spy)
    assert aws.parallel_map(lambda x: x * 2, [1, 2, 3]) == [2, 4, 6]
    assert slices and slices[0] <= 0.2


def test_parallel_map_interrupt_returns_without_joining(monkeypatch):
    gate = threading.Event()

    def interrupted(futures, poll=0.2):
        raise KeyboardInterrupt

    monkeypatch.setattr(aws, "wait_polling", interrupted)
    start = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            aws.parallel_map(lambda x: gate.wait(30), [1, 2])
        assert time.monotonic() - start < 1.5
    finally:
        gate.set()


def test_start_daemon_thread_is_daemon_and_carries_errors():
    def bad():
        raise ValueError("x")

    future = aws.start_daemon(bad)
    aws.wait_polling([future])
    assert isinstance(future.exception(), ValueError)
    assert aws.start_daemon(lambda: 5).result(timeout=5) == 5


# ---------------------------------------------------------------- git repo helpers


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


@pytest.fixture
def pushed_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    bare = tmp_path / "remote.git"
    work = tmp_path / "work"
    work.mkdir()
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    _git(work, "config", "core.autocrlf", "false")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-qm", "init")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")
    (work / "a.txt").write_text("b\n", encoding="utf-8")  # a dirty tree on a pushed HEAD
    return work


def _snapshot(root):
    gitlocal.prime_probe(root, gitlocal.probe(root))
    return gitlocal.snapshot_patch(root)


def test_patch_path_works_for_plain_untracked_file(pushed_repo):
    (pushed_repo / "new.txt").write_bytes(b"x\n")
    snap = _snapshot(pushed_repo)
    assert snap is not None


def test_crlf_file_with_text_eol_attribute_uses_the_bundle(pushed_repo):
    (pushed_repo / ".gitattributes").write_text("*.sh text eol=lf\n", encoding="utf-8")
    _git(pushed_repo, "add", ".gitattributes")
    _git(pushed_repo, "commit", "-qm", "attrs")
    _git(pushed_repo, "push", "-q", "origin", "main")
    (pushed_repo / "a.txt").write_text("c\n", encoding="utf-8")
    (pushed_repo / "a.sh").write_bytes(b"#!/bin/sh\r\necho hi\r\n")
    assert _snapshot(pushed_repo) is None


def test_crlf_file_without_attributes_and_autocrlf_false_keeps_the_patch_path(pushed_repo):
    (pushed_repo / "w.txt").write_bytes(b"x\r\ny\r\n")
    assert _snapshot(pushed_repo) is not None


def test_crlf_file_with_autocrlf_unset_and_no_attributes_keeps_the_patch_path(pushed_repo):
    _git(pushed_repo, "config", "--unset", "core.autocrlf")
    (pushed_repo / "w.txt").write_bytes(b"x\r\ny\r\n")
    assert _snapshot(pushed_repo) is not None


def test_crlf_file_with_text_auto_attribute_and_autocrlf_unset_uses_the_bundle(pushed_repo):
    _git(pushed_repo, "config", "--unset", "core.autocrlf")
    (pushed_repo / ".git" / "info" / "attributes").write_text("* text=auto\n", encoding="utf-8")
    (pushed_repo / "w.txt").write_bytes(b"x\r\ny\r\n")
    assert _snapshot(pushed_repo) is None


def test_binary_file_with_cr_does_not_need_the_bundle(pushed_repo):
    (pushed_repo / ".git" / "info" / "attributes").write_text("* text=auto\n", encoding="utf-8")
    (pushed_repo / "d.bin").write_bytes(b"\x00\r\n\xff")
    assert _snapshot(pushed_repo) is not None


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_target_backslashes_become_slashes(pushed_repo, monkeypatch):
    os.symlink("target", pushed_repo / "ln")
    monkeypatch.setattr(os, "readlink", lambda p: "..\\x\\y")
    snap = _snapshot(pushed_repo)
    assert snap is not None
    import tarfile
    with tarfile.open(snap.path) as tar:
        assert tar.extractfile("files/0").read() == b"../x/y"


# ---------------------------------------------------------------- capped diff


def test_probe_drops_a_diff_over_the_cap_and_kills_only_that_child(pushed_repo, monkeypatch):
    monkeypatch.setattr(gitlocal, "MAX_PATCH_BYTES", 1024)
    (pushed_repo / "a.txt").write_bytes(os.urandom(200_000))
    found = gitlocal.probe(pushed_repo)
    assert found.diff is None and found.pushed and not found.state.clean


def test_probe_keeps_a_small_diff(pushed_repo):
    found = gitlocal.probe(pushed_repo)
    assert found.diff and b"a.txt" in found.diff


def test_capped_git_reports_a_missing_git_as_an_exception(monkeypatch, tmp_path):
    def nope(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "Popen", nope)
    assert isinstance(gitlocal._capped_git(tmp_path, ("status",), 10, None), Exception)


# ---------------------------------------------------------------- toplevel


def test_find_toplevel_on_windows_does_not_resolve(monkeypatch, tmp_path):
    (tmp_path / "r").mkdir()
    _git(tmp_path / "r", "init", "-q")
    monkeypatch.setattr(gitlocal.sys, "platform", "win32")

    def no_resolve(self, *a, **k):
        raise AssertionError("resolve() must not be used on win32")

    monkeypatch.setattr(Path, "resolve", no_resolve)
    sub = tmp_path / "r" / "sub"
    sub.mkdir()
    found = gitlocal._find_toplevel(sub)
    assert found is not None and Path(os.path.abspath(found)) == Path(os.path.abspath(tmp_path / "r"))
