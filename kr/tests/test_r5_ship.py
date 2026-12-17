"""R5 ship: the main push is atomic again (no delete lands while main is refused), a delete of a branch the fork
already lost is retried without it, and git pushes run with a C locale so their errors are read in English."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from nightshift import ship
from nightshift.config import KrError

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake server uses a shell hook")


def _git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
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
    (work / "a.txt").write_text("a\n", encoding="utf-8", newline="\n")
    _git(work, "add", "a.txt")
    _git(work, "commit", "-qm", "one")
    _git(work, "push", "-q", "origin", "main")
    for name in ("agent/x", "agent/y"):
        _git(work, "push", "-q", "origin", f"main:refs/heads/{name}")
    _git(work, "fetch", "-q", "origin")
    (work / "a.txt").write_text("b\n", encoding="utf-8", newline="\n")
    _git(work, "commit", "-qam", "two")
    return bare, work


def _hook(bare, body):
    hook = bare / "hooks" / "update"
    hook.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    hook.chmod(0o755)


def _heads(bare):
    return set(_git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


@posix_only
def test_refused_main_keeps_every_fork_branch(repos):
    bare, work = repos
    _hook(bare, '[ "$1" = "refs/heads/main" ] && { echo "protected branch" >&2; exit 1; }\nexit 0\n')
    with pytest.raises(KrError):
        ship._push_main(work, "origin", ["agent/x"])
    assert "agent/x" in _heads(bare)


@posix_only
def test_gone_branch_is_dropped_and_the_live_one_deleted(repos):
    bare, work = repos
    _git(bare, "update-ref", "-d", "refs/heads/agent/x")
    z = "0" * 40
    _hook(bare, f'[ "$2" = "{z}" ] && [ "$3" = "{z}" ] && {{ echo "remote ref does not exist" >&2; exit 1; }}\nexit 0\n')
    done = ship._push_main(work, "origin", ["agent/x", "agent/y"])
    assert done == {"agent/x", "agent/y"}
    assert _heads(bare) == {"main"}
    assert _git(bare, "rev-parse", "main").strip() == _git(work, "rev-parse", "HEAD").strip()


@posix_only
def test_refused_main_with_a_gone_branch_still_raises_and_keeps_the_live_one(repos):
    bare, work = repos
    _git(bare, "update-ref", "-d", "refs/heads/agent/x")
    z = "0" * 40
    _hook(bare, f'[ "$1" = "refs/heads/main" ] && {{ echo "protected" >&2; exit 1; }}\n'
                f'[ "$3" = "{z}" ] && {{ echo "remote ref does not exist" >&2; exit 1; }}\nexit 0\n')
    with pytest.raises(KrError):
        ship._push_main(work, "origin", ["agent/x", "agent/y"])
    assert "agent/y" in _heads(bare)


def test_push_args_are_atomic_and_pushes_use_the_c_locale(monkeypatch):
    seen = []

    def fake(args, **kw):
        seen.append((args, kw.get("env")))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setattr(ship.subprocess, "run", fake)
    ship._push_main("x", "origin", ["agent/x"])
    ship.run(["git", "status"])
    (push, penv), (_, senv) = seen
    assert "--atomic" in push and penv["LC_ALL"] == "C" and penv["LANGUAGE"] == "C"
    assert senv["LC_ALL"] == "de_DE.UTF-8" and senv["GIT_TERMINAL_PROMPT"] == "0"  # only a push forces C


def test_already_gone_reads_crlf_text():
    assert ship._already_gone(subprocess.CompletedProcess([], 1, "", "error: remote ref does not exist\r\n"))


def test_german_text_is_not_understood_so_the_env_must_stay_c():
    res = subprocess.CompletedProcess([], 1, "", "Fehler: Remote-Referenz existiert nicht\r\n")
    assert not ship._already_gone(res)  # why the C locale is forced for pushes

