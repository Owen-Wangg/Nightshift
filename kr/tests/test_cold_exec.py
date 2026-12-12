"""The cold-exec warm-up steps in kiro/warmup.py: they touch what the first kr exec job reads, never fail."""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kiro/warmup.py runs in the Linux image")


def _load():
    spec = importlib.util.spec_from_file_location("kr_warmup_cold", KIRO / "warmup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@linux_only
def test_cold_dirs_create_the_cache_and_work_folders(tmp_path, monkeypatch):
    wu = _load()
    monkeypatch.setattr(wu, "REPO_CACHE", str(tmp_path / "repos"))
    monkeypatch.setattr(wu, "WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setattr(wu, "JOBS_DIR", str(tmp_path / "no-such-mount" / "jobs"))
    assert wu.warm_cold_dirs() is True
    assert (tmp_path / "repos").is_dir() and (tmp_path / "work").is_dir()
    assert not (tmp_path / "no-such-mount").exists()  # the job folder is only looked at, never created


@linux_only
@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_exec_git_leaves_no_trace_and_makes_no_network_call(tmp_path, monkeypatch):
    wu = _load()
    seen = []
    real = subprocess.run
    monkeypatch.setattr(wu.subprocess, "run", lambda args, **k: seen.append(list(args)) or real(args, **k))
    assert wu.warm_exec_git(str(tmp_path)) is True
    assert not any(a[:2] in (["git", "ls-remote"], ["git", "clone"]) for a in seen)
    assert not any(len(a) > 2 and a[1] == "fetch" and "http" in " ".join(a) for a in seen)
    assert (tmp_path / "cache.git" / "HEAD").exists()
    assert not (tmp_path / "exec-tree").exists()  # the worktree is removed again


def test_boto_step_builds_both_clients_and_fails_soft(monkeypatch):
    wu = _load()
    assert "boto3.client('s3'" in wu.BOTO_CLIENTS and "boto3.client('bedrock-agentcore'" in wu.BOTO_CLIENTS
    monkeypatch.setattr(wu, "KR_PYTHON", "/nonexistent/python")
    assert wu.warm_boto_clients() is False


def test_cold_steps_run_in_main_and_git_steps_stay_in_order(monkeypatch, capsys):
    wu = _load()
    monkeypatch.setattr(wu.shutil, "which", lambda name: None)
    monkeypatch.setattr(wu, "KR_PYTHON", "/nonexistent/python")
    monkeypatch.setattr(wu, "KR_REMOTE", "/nonexistent/kr-remote")
    monkeypatch.setattr(wu, "warm_cold_dirs", lambda: (_ for _ in ()).throw(OSError("read-only")))
    assert wu.main() == 0
    err = capsys.readouterr().err
    assert err.index("] job-start ") < err.index("] cold-git ")  # the git steps share one worker; the rest run in parallel
    assert "] cold-boto " in err
    assert "cold-dirs" in err and "failed: OSError" in err
