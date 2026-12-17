"""r5 hardening of kiro/ns-remote: a crashed job's marker, and the caps and checks of the patch import."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from conftest import unique_job_id

# Unique per process: ns-remote sweeps processes by NS_JOB_ID, so a fixed id could kill another run's job.
JOB_1 = unique_job_id()
JOB_2 = unique_job_id()
JOB_3 = unique_job_id()
JOB_4 = unique_job_id()
JOB_5 = unique_job_id()
JOB_6 = unique_job_id()
JOB_7 = unique_job_id()
JOB_8 = unique_job_id()
JOB_9 = unique_job_id()
JOB_10 = unique_job_id()


linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote runs on the Linux VM")
pytestmark = linux_only

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "ns-remote"
NOW = 2_000_000_000.0
ZERO = "0" * 40


@pytest.fixture()
def rem():
    loader = importlib.machinery.SourceFileLoader("ns_remote_r5_vm", str(SCRIPT))
    spec = importlib.util.spec_from_loader("ns_remote_r5_vm", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ running_jobs


def _marker(folder: Path, name: str, age: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / name
    marker.touch()
    os.utime(marker, (NOW - age, NOW - age))


def test_a_crashed_job_marker_stops_counting_after_a_minute(rem, monkeypatch, tmp_path):
    monkeypatch.setattr(rem, "job_state", lambda job_id: "stopped")
    _marker(tmp_path, "crashed", 5 * 60)
    assert rem.running_jobs(tmp_path, NOW) == 1
    assert rem.xdist_workers(8, rem.running_jobs(tmp_path, NOW)) == 8  # not halved
    _marker(tmp_path, "starting", 30)
    _marker(tmp_path, "starting2", 30)
    assert rem.running_jobs(tmp_path, NOW) == 2


def test_a_live_job_counts_whatever_its_marker_age(rem, monkeypatch, tmp_path):
    monkeypatch.setattr(rem, "job_state", lambda job_id: "running")
    _marker(tmp_path, "a", 3 * 3600)
    _marker(tmp_path, "b", 5 * 60)
    assert rem.running_jobs(tmp_path, NOW) == 2


# ------------------------------------------------------------------ import_patch


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    done = subprocess.run(["git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    folder = tmp_path / "cache"
    folder.mkdir()
    _git(folder, "init", "-q")
    (folder / "a.txt").write_text("one\n", encoding="utf-8", newline="\n")
    _git(folder, "add", "a.txt")
    _git(folder, "commit", "-q", "-m", "base")
    return folder, _git(folder, "rev-parse", "HEAD")


def _tar(path: Path, members) -> None:
    with tarfile.open(str(path), "w") as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def _run(rem, monkeypatch, tmp_path, repo, job_id, tar_builder):
    cache, base = repo
    built = tmp_path / "upload.tar"
    tar_builder(built)

    class S3:
        def download_file(self, bucket, key, dest):
            Path(dest).write_bytes(built.read_bytes())

    monkeypatch.setattr(rem, "_fetch_commit", lambda *a, **k: (cache, None))
    monkeypatch.setattr(rem, "exchange_prefix", lambda: "p/")
    monkeypatch.setattr(rem, "s3_client", lambda: S3())
    monkeypatch.setenv("NS_BUCKET", "b")
    spec = {"bundle": {"key": "p/k", "patch_base": base}, "repo": {"slug": "a/b"}}
    return rem.import_patch(job_id, spec, lambda message: None, [])


def _manifest(entries):
    return ("manifest.json", json.dumps(entries).encode())


GOOD_PATCH = (b"diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n")


def test_a_plain_patch_still_imports(rem, monkeypatch, tmp_path, repo):
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_1,
                  lambda p: _tar(p, [("patch.diff", GOOD_PATCH), _manifest([{"path": "n.txt", "mode": "100644"}]),
                                     ("files/0", b"new\n")]))
    assert result["ok"] is True, result
    assert _git(repo[0], "show", f"{result['commit']}:a.txt") == "two"
    assert _git(repo[0], "show", f"{result['commit']}:n.txt") == "new"


def test_a_member_bigger_than_the_cap_is_refused_before_it_is_read(rem, monkeypatch, tmp_path, repo):
    def build(path):
        info = tarfile.TarInfo("patch.diff")
        info.size = 4 * 1024 ** 3  # a header only: nothing follows, so a read would fail with a different text
        path.write_bytes(info.tobuf(tarfile.GNU_FORMAT))

    result = _run(rem, monkeypatch, tmp_path, repo, JOB_2, build)
    assert result["reason"] == "invalid-patch" and "too big" in result["detail"]


def test_members_together_over_the_cap_are_refused(rem, monkeypatch, tmp_path, repo):
    monkeypatch.setattr(rem, "PATCH_MAX_BYTES", 10)
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_3,
                  lambda p: _tar(p, [("patch.diff", b"x" * 6), _manifest([]), ("files/0", b"y" * 6)]))
    assert result["reason"] == "invalid-patch" and "too big" in result["detail"]


def test_a_deeply_nested_manifest_is_invalid_patch_not_a_crash(rem, monkeypatch, tmp_path, repo):
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_4,
                  lambda p: _tar(p, [("manifest.json", b"[" * 100000)]))
    assert result["ok"] is False and result["reason"] == "invalid-patch"


def test_a_memory_error_is_invalid_patch(rem, monkeypatch, tmp_path, repo):
    def boom(data):
        raise MemoryError

    monkeypatch.setattr(rem.json, "loads", boom)
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_5,
                  lambda p: _tar(p, [_manifest([])]))
    assert result["reason"] == "invalid-patch"


@pytest.mark.parametrize("name", ["patch.diff", "manifest.json"])
def test_a_duplicate_member_is_refused(rem, monkeypatch, tmp_path, repo, name):
    members = [("patch.diff", b""), _manifest([])]
    members.append((name, b"" if name == "patch.diff" else b"[]"))
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_6, lambda p: _tar(p, members))
    assert result["reason"] == "invalid-patch" and "duplicate" in result["detail"]


def _gitlink_patch(repo_dir: Path) -> bytes:
    _git(repo_dir, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    patch = _git(repo_dir, "diff", "--cached", "--binary").encode() + b"\n"
    _git(repo_dir, "update-index", "--force-remove", "sub")
    return patch


def test_a_gitlink_patch_is_refused_by_its_header(rem, monkeypatch, tmp_path, repo):
    patch = _gitlink_patch(repo[0])
    assert b"160000" in patch
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_7,
                  lambda p: _tar(p, [("patch.diff", patch), _manifest([])]))
    assert result["reason"] == "invalid-patch" and "160000" in result["detail"]


def test_a_gitlink_patch_is_refused_by_the_git_summary_too(rem, monkeypatch, tmp_path, repo):
    """The header scan is the first layer; with it off, `git apply --summary` still catches the mode."""
    monkeypatch.setattr(rem, "GITLINK_HEADER", __import__("re").compile(rb"(?!)"))
    patch = _gitlink_patch(repo[0])
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_8,
                  lambda p: _tar(p, [("patch.diff", patch), _manifest([])]))
    assert result["reason"] == "invalid-patch" and "160000" in result["detail"]


@pytest.mark.parametrize("path", [".gitmodules", ".GIT/config", ".Git/hooks/x", "d/.GITMODULES", ".git /x"])
def test_a_patch_touching_git_or_gitmodules_names_is_refused(rem, monkeypatch, tmp_path, repo, path):
    patch = (f"diff --git a/{path} b/{path}\nnew file mode 100644\nindex {ZERO}..{'1' * 40}\n"
             f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+x\n").encode()
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_9,
                  lambda p: _tar(p, [("patch.diff", patch), _manifest([])]))
    assert result["reason"] == "invalid-patch" and "not allowed" in result["detail"]


def test_a_renamed_path_in_the_numstat_is_checked_too(rem):
    assert rem._numstat_paths("1\t0\tplain\0") == ["plain"]
    assert rem._numstat_paths("0\t0\t\0old.txt\0.GITMODULES\0") == ["old.txt", ".GITMODULES"]
    assert rem._unsafe_patch_path(".GITMODULES") and not rem._unsafe_patch_path("sub/.gitignore")


@pytest.mark.parametrize("path", [".gitmodules", ".GIT/x", "a/.Git"])
def test_a_manifest_path_with_git_name_variants_is_refused(rem, monkeypatch, tmp_path, repo, path):
    result = _run(rem, monkeypatch, tmp_path, repo, JOB_10,
                  lambda p: _tar(p, [("patch.diff", b""), _manifest([{"path": path, "mode": "100644"}]),
                                     ("files/0", b"x")]))
    assert result["reason"] == "invalid-patch" and "bad manifest entry" in result["detail"]
