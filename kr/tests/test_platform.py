"""Windows and macOS behavior that must hold on every OS: progress streams, bundles, temp files, quoting."""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from kiro_remote import commands as c
from kiro_remote import config, gitlocal
from kiro_remote.config import KrError


def test_progress_goes_to_stderr_off_windows(monkeypatch):
    monkeypatch.delenv("KR_PROGRESS", raising=False)
    monkeypatch.setattr(config.sys, "platform", "linux")
    assert config.progress_stream() is sys.stderr


def test_progress_goes_to_stdout_on_windows(monkeypatch):
    """PowerShell 5.1 shows NativeCommandError for stderr lines even when kr exits 0."""
    monkeypatch.delenv("KR_PROGRESS", raising=False)
    monkeypatch.setattr(config.sys, "platform", "win32")
    assert config.progress_stream() is sys.stdout


@pytest.mark.parametrize(("platform", "choice", "expected"), [
    ("win32", "stderr", "err"), ("linux", "stdout", "out"), ("linux", "STDOUT", "out"), ("win32", "bogus", "out"),
])
def test_progress_can_be_overridden(monkeypatch, platform, choice, expected):
    monkeypatch.setenv("KR_PROGRESS", choice)
    monkeypatch.setattr(config.sys, "platform", platform)
    assert config.progress_stream() is (sys.stdout if expected == "out" else sys.stderr)


def test_say_follows_the_progress_stream(monkeypatch, capsys):
    monkeypatch.setenv("KR_PROGRESS", "stdout")
    c.say("working")
    captured = capsys.readouterr()
    assert captured.out == "working\n" and captured.err == ""


def test_errors_stay_on_stderr_even_when_progress_is_stdout(monkeypatch, capsys):
    from kiro_remote import cli

    monkeypatch.setenv("KR_PROGRESS", "stdout")
    monkeypatch.setattr(cli, "_dispatch", lambda args: (_ for _ in ()).throw(KrError("boom")))
    assert cli.main(["status"]) == 2
    captured = capsys.readouterr()
    assert captured.err == "kr: boom\n" and captured.out == ""


def test_main_makes_output_utf8_for_legacy_code_pages(monkeypatch):
    from kiro_remote import cli

    seen = []

    class Stream:
        def reconfigure(self, **kwargs):
            seen.append(kwargs)

    monkeypatch.setattr(cli.sys, "stdout", Stream())
    monkeypatch.setattr(cli.sys, "stderr", Stream())
    monkeypatch.setattr(cli, "_dispatch", lambda args: 0)
    assert cli.main(["status"]) == 0
    assert seen == [{"encoding": "utf-8", "errors": "replace"}] * 2


def _repo(path: Path) -> Path:
    path.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["config", "core.autocrlf", "false"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    (path / "a.txt").write_bytes(b"one\r\ntwo\n")  # mixed line endings must survive untouched
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)
    return path


def test_bundle_keeps_line_endings_and_works_in_a_temp_path_with_spaces(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "my repo")
    (repo / "b.txt").write_bytes(b"x\r\ny\r\n")
    spaced = tmp_path / "temp dir"
    spaced.mkdir()
    monkeypatch.setattr(gitlocal.tempfile, "tempdir", str(spaced))
    snap = gitlocal.snapshot_bundle(repo, kind="files")
    assert snap.path.parent.parent == spaced and snap.path.read_bytes().startswith(b"# v2 git bundle\n")
    clone = tmp_path / "clone"
    clone.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=clone, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=clone, check=True)
    subprocess.run(["git", "fetch", "-q", str(snap.path), snap.ref], cwd=clone, check=True)
    subprocess.run(["git", "checkout", "-q", snap.commit], cwd=clone, check=True)
    assert (clone / "a.txt").read_bytes() == b"one\r\ntwo\n"
    assert (clone / "b.txt").read_bytes() == b"x\r\ny\r\n"
    snap.path.unlink()
    assert not list(spaced.glob("kr-*.bundle")) and not list(spaced.glob("kr-????????"))  # index folder gone
    assert [p for p in spaced.glob("kr-bundle-*") if not list(p.iterdir())]  # only the empty private bundle dir


def test_a_failed_bundle_leaves_no_file_behind(tmp_path, monkeypatch):
    repo = _repo(tmp_path / "repo")
    spaced = tmp_path / "tmp"
    spaced.mkdir()
    monkeypatch.setattr(gitlocal.tempfile, "tempdir", str(spaced))
    real = gitlocal._git

    def failing(*args, **kwargs):
        if args[0] == "bundle":
            from pathlib import Path

            Path(next(a for a in args if a.endswith(".bundle"))).write_bytes(b"partial")
            raise KrError("git bundle failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(gitlocal, "_git", failing)
    with pytest.raises(KrError):
        gitlocal.snapshot_bundle(repo, kind="files")
    assert list(spaced.iterdir()) == []


def test_fetch_paths_are_made_posix_and_quoted_for_the_remote_shell(monkeypatch):
    calls = []

    class Remote:
        def run_json(self, command):
            calls.append(command)
            return {"bytes": 0}

    class Ctx:
        class cfg:
            developer = "dev"

    monkeypatch.setattr(c, "_download_and_extract", lambda *a: None)
    c._fetch(Ctx(), Remote(), "j1", ["out\\my file.txt", "/abs/x y", "it's"], Path("."))
    words = shlex.split(calls[0])
    assert words[-3:] == ["out/my file.txt", "/abs/x y", "it's"]


def test_download_extracts_into_a_temp_folder_and_cleans_up(tmp_path, monkeypatch):
    import tarfile

    src = tmp_path / "src"
    src.mkdir()
    (src / "r.txt").write_text("hi")
    made = []

    class S3:
        def head_object(self, **kwargs):
            return {"ContentLength": 10}

        def download_file(self, bucket, key, filename):
            made.append(Path(filename).parent)
            with tarfile.open(filename, "w:gz") as tar:
                tar.add(src / "r.txt", arcname="r.txt")

        def delete_object(self, **kwargs):
            pass

    class Ctx:
        class cfg:
            bucket = "b"

        def s3(self):
            return S3()

    dest = tmp_path / "dest dir"
    c._download_and_extract(Ctx(), "k", dest)
    assert (dest / "r.txt").read_text() == "hi"
    assert not made[0].exists()


def test_the_repository_forces_lf_for_files_the_linux_image_runs():
    root = Path(__file__).resolve().parents[2]
    rules = (root / ".gitattributes").read_text()
    assert "kiro/** text eol=lf" in rules and "*.sh text eol=lf" in rules
