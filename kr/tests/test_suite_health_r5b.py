"""Suite health: the legacy tar fallback stays warning-free, and shared helpers stay shared."""

from __future__ import annotations

import io
import os
import sys
import tarfile
import warnings
from pathlib import Path

import pytest

from kiro_remote import commands as c
from kiro_remote import doctor, gitlocal

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def test_the_legacy_extract_passes_a_filter_so_python_312_does_not_warn(tmp_path):
    archive = tmp_path / "a.tgz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"hello"
        info = tarfile.TarInfo("sub/f.txt")
        info.size = len(data)
        info.mode = 0o4777
        tar.addfile(info, io.BytesIO(data))
    dest = tmp_path / "out"
    dest.mkdir()
    with warnings.catch_warnings(), tarfile.open(archive) as tar:
        warnings.simplefilter("error")
        c._safe_extract(tar, dest)
    assert (dest / "sub" / "f.txt").read_text() == "hello"
    if os.name != "nt":  # Windows has no group/other or setuid bits
        assert (dest / "sub" / "f.txt").stat().st_mode & 0o7022 == 0  # no setuid/sticky/group+other write


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib is 3.11+")
def test_pytest_turns_leaked_resources_and_our_deprecations_into_errors():
    import tomllib

    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
    assert "error::ResourceWarning" in config["filterwarnings"]
    assert "error::DeprecationWarning:kiro_remote" in config["filterwarnings"]


def test_unfinished_jobs_uses_the_same_exit_code_read_as_the_rest_of_commands(monkeypatch):
    from types import SimpleNamespace

    ctx = SimpleNamespace(state=SimpleNamespace(jobs=[SimpleNamespace(id=f"j{i}", session="s") for i in range(3)]))
    seen = []

    def fake_exit_code(_ctx, job_id):
        seen.append(job_id)
        return "0" if job_id == "j1" else None

    monkeypatch.setattr(c, "_exit_code", fake_exit_code)
    assert c._unfinished_jobs(ctx, "s") == ["j0", "j2"]
    assert sorted(seen) == ["j0", "j1", "j2"]


def test_gitlocal_and_doctor_use_the_shared_say_helper():
    assert gitlocal.say is c.say and doctor.say is c.say
    assert not hasattr(gitlocal, "progress_stream") and not hasattr(doctor, "progress_stream")
