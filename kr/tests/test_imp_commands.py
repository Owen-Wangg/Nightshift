"""Robustness fixes in commands.py: fetch paths, follow backoff, exec repo name, status rows, safe extract."""
from __future__ import annotations

import io
import json
import os
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from kiro_remote import commands as c
from kiro_remote.config import KrError

# ---------------------------------------------------------------- fetch paths


def test_git_bash_rewritten_prefix_is_mapped_back():
    assert c._normalize_fetch_path("C:/Program Files/Git/mnt/s3files/x") == "/mnt/s3files/x"
    assert c._normalize_fetch_path("D:/Program Files (x86)/Git/mnt/s3files/x.txt") == "/mnt/s3files/x.txt"


@pytest.mark.parametrize("path", ["C:\\x", "C:/x", "\\\\server\\share\\f"])
def test_drive_letter_and_unc_paths_are_rejected_with_a_hint(path):
    with pytest.raises(KrError, match="MSYS_NO_PATHCONV"):
        c._normalize_fetch_path(path)


def test_backslashes_are_converted_only_for_windows_style_relative_paths():
    assert c._normalize_fetch_path("out\\a.txt") == "out/a.txt"
    assert c._normalize_fetch_path("dir/we\\ird") == "dir/we\\ird"
    assert c._normalize_fetch_path("/abs/we\\ird") == "/abs/we\\ird"


def test_cmd_fetch_treats_a_mapped_git_bash_path_as_absolute(monkeypatch):
    used = []

    class Sess:
        def __enter__(self):
            return "remote"

        def __exit__(self, *a):
            return False

    ctx = SimpleNamespace(
        state=SimpleNamespace(find_job=lambda ref: SimpleNamespace(id="j1", session="s")),
        tool_session=lambda session=None: used.append("tool") or Sess(),
        job_session=lambda session=None: used.append("job") or Sess(),
    )
    seen = []
    monkeypatch.setattr(c, "_fetch", lambda ctx_, remote, job_id, paths, dest: seen.append(paths))
    c.cmd_fetch(ctx, ["C:/Program Files/Git/mnt/s3files/x"], None, ".")
    assert used == ["tool"]
    assert seen == [["/mnt/s3files/x"]]


# ---------------------------------------------------------------- follow backoff


def test_follow_sleeps_with_capped_growing_delays(monkeypatch):
    sleeps = []
    monkeypatch.setattr(c.time, "sleep", sleeps.append)

    class Silent:
        def run(self, command, on_text=None, **_):
            raise KrError("closed")

    with pytest.raises(KrError, match="closed"):
        c.follow(Silent(), "job-1")
    assert len(sleeps) == c._MAX_RECONNECTS
    assert max(sleeps) <= c._BACKOFF_CAP
    assert sleeps[-1] > sleeps[0]


def test_follow_legacy_also_backs_off(monkeypatch):
    sleeps = []
    monkeypatch.setattr(c.time, "sleep", sleeps.append)

    class Down:
        def run(self, command, on_text=None, **_):
            raise KrError("closed")

    with pytest.raises(KrError):
        c.follow_legacy(Down(), "job-1", True, 0)
    assert len(sleeps) == c._MAX_RECONNECTS


# ---------------------------------------------------------------- exec repo


def test_exec_repo_with_an_empty_folder_name_falls_back(monkeypatch):
    def no_repo(*a, **k):
        raise KrError("no repo")

    monkeypatch.setattr(c, "detect_repo", no_repo)
    monkeypatch.setattr(c, "github_remote_urls", lambda root: {})
    ctx = SimpleNamespace(cfg=SimpleNamespace(github_user="u"))
    assert c._exec_repo(ctx, Path("/"))["slug"] == "local/repo"
    assert c._exec_repo(ctx, Path("/tmp/my proj"))["slug"] == "local/my-proj"


# ---------------------------------------------------------------- status rows


class _S3:
    def __init__(self, files):
        self.files = files


def test_job_from_s3_tolerates_non_string_fields(monkeypatch):
    files = {"spec.json": json.dumps({"mode": 5, "command": ["a"], "prompt": 7, "repo": {"slug": 3}}),
             "exit_code": "0"}
    monkeypatch.setattr(c, "_s3_text", lambda s3, bucket, key: files.get(key.rsplit("/", 1)[-1]))
    row = c._job_from_s3(None, "b", "jobs/dev/j1/", 0)
    assert row["mode"] is None and row["repo"] is None and row["summary"] == ""


def test_clean_rows_skips_malformed_rows():
    rows = [None, "x", {"id": 1, "state": "running"}, {"id": "j1"},
            {"id": "j2", "state": "running", "summary": 5, "started_at": None}]
    assert c._clean_rows(rows) == [{"id": "j2", "state": "running", "started_at": "", "mode": None,
                                    "repo": None, "summary": ""}]
    assert c._clean_rows({"not": "a list"}) == []


# ---------------------------------------------------------------- unfinished jobs


def test_unfinished_jobs_reads_all_jobs_and_keeps_order(monkeypatch):
    jobs = [SimpleNamespace(id=f"j{i}", session="s") for i in range(5)] + [SimpleNamespace(id="x", session="o")]
    ctx = SimpleNamespace(state=SimpleNamespace(jobs=jobs), cfg=SimpleNamespace(bucket="b", developer="d"),
                          s3=lambda: object())
    monkeypatch.setattr(c, "_s3_text", lambda s3, bucket, key: "0" if ("/j1/" in key or "/j3/" in key) else None)
    assert c._unfinished_jobs(ctx, "s") == ["j0", "j2", "j4"]


def test_unfinished_jobs_gives_empty_on_s3_error(monkeypatch):
    jobs = [SimpleNamespace(id="j0", session="s")]
    ctx = SimpleNamespace(state=SimpleNamespace(jobs=jobs), cfg=SimpleNamespace(bucket="b", developer="d"),
                          s3=lambda: object())

    def boom(*a):
        raise RuntimeError("down")

    monkeypatch.setattr(c, "_s3_text", boom)
    assert c._unfinished_jobs(ctx, "s") == []


# ---------------------------------------------------------------- manual extract


def _tar(path: Path, *members: tarfile.TarInfo, data: bytes = b"hi") -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for member in members:
            tar.addfile(member, io.BytesIO(data) if member.isreg() else None)
    return path


def _file(name: str) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = 2
    return info


def _link(name: str, target: str, hard: bool = False) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = tarfile.LNKTYPE if hard else tarfile.SYMTYPE
    info.linkname = target
    return info


def _dev(name: str, kind: bytes) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    return info


def _bad_members():
    return [
        [_file("/abs.txt")],
        [_file("../up.txt")],
        [_file("a/../../up.txt")],
        [_file("a\\b.txt")],
        [_file("C:/x.txt")],
        [_link("l", "../../etc/passwd")],
        [_link("l", "/etc/passwd")],
        [_link("l", "/etc/passwd", hard=True)],
        [_link("l", ".."), _file("l/x.txt")],
        [_dev("dev", tarfile.CHRTYPE)],
        [_dev("dev", tarfile.BLKTYPE)],
        [_dev("dev", tarfile.FIFOTYPE)],
    ]


@pytest.mark.parametrize("members", _bad_members())
def test_manual_extract_refuses_what_the_data_filter_refuses(tmp_path, members):
    archive = _tar(tmp_path / "a.tgz", *members)
    dest = tmp_path / "out"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(KrError, match="unsafe path"):
        c._safe_extract(tar, dest)
    assert not (tmp_path / "up.txt").exists()
    assert list(dest.iterdir()) == []


def test_manual_extract_accepts_normal_content_and_strips_modes(tmp_path):
    info = _file("sub/ok.txt")
    info.mode = 0o4777
    archive = _tar(tmp_path / "a.tgz", info, _link("sub/ln", "ok.txt"))
    dest = tmp_path / "out"
    dest.mkdir()
    with tarfile.open(archive) as tar:
        c._safe_extract(tar, dest)
    assert (dest / "sub" / "ok.txt").read_text() == "hi"
    if os.name != "nt":  # Windows has no group/other or setuid bits to strip
        assert (dest / "sub" / "ok.txt").stat().st_mode & 0o7022 == 0


@pytest.mark.parametrize("name", [".git:$I30:$INDEX_ALLOCATION/hooks/pre-commit", ".git::$INDEX_ALLOCATION/hooks/p",
                                  "GIT~1/hooks/pre-commit", "git~2/x", "dir/f.txt:stream", "COM\u00b9", "lpt\u00b2.txt",
                                  "a<b", "a|b", "q?", "w*", 'x"y', "dir/NUL.txt", "com1"])
def test_extract_refuses_windows_stream_short_name_and_reserved_names(tmp_path, name, monkeypatch):
    monkeypatch.setattr(c, "_on_windows", lambda: True)
    archive = _tar(tmp_path / "a.tgz", _file(name))
    dest = tmp_path / "out"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(KrError, match="unsafe path"):
        c._safe_extract(tar, dest)


@pytest.mark.skipif(os.name == "nt", reason="the names are not legal on Windows")
@pytest.mark.parametrize("name", ["src/a:b.py", "tests/__snapshots__/test_x.py::test_a.ambr", "public/what?.png",
                                  "a*b.txt", "git~1/x", "con.txt"])
def test_extract_accepts_names_that_are_legal_off_windows(tmp_path, name):
    archive = _tar(tmp_path / "a.tgz", _file(name))
    dest = tmp_path / "out"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(c, "_on_windows", lambda: False)
        c._extract(archive, dest)
    assert (dest / name).is_file()


@pytest.mark.parametrize("windows", [True, False])
@pytest.mark.parametrize("name", [".git/hooks/x", "a/.GIT/config", ".git ./x"])
def test_extract_refuses_git_members_on_every_platform(tmp_path, name, windows, monkeypatch):
    monkeypatch.setattr(c, "_on_windows", lambda: windows)
    archive = _tar(tmp_path / "a.tgz", _file(name))
    dest = tmp_path / "out"
    dest.mkdir()
    with tarfile.open(archive) as tar, pytest.raises(KrError, match="unsafe path"):
        c._safe_extract(tar, dest)
