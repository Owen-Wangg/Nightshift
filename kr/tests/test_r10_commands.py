"""kr fetch refuses .git members; kr logs prefers output-final.log once the job has ended."""

from __future__ import annotations

import io
import tarfile

import pytest
import test_commands
from test_commands import JOB, FakeS3, add_job, no_session, use_s3

from kiro_remote import commands as c
from kiro_remote.config import KrError

ctx = test_commands.ctx  # the fixture of test_commands

def make_tar(path, members):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize("name", [".git/hooks/pre-commit", "sub/.git/config", "./.GIT/hooks/x", ".git ./config"])
def test_extract_refuses_git_members(tmp_path, name):
    archive = tmp_path / "a.tar.gz"
    make_tar(archive, [("ok.txt", b"1"), (name, b"x")])
    dest = tmp_path / "dest"
    with pytest.raises(KrError, match="unsafe path"):
        c._extract(archive, dest)
    assert not (dest / ".git").exists()


def test_extract_refuses_links_into_git(tmp_path):
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        link = tarfile.TarInfo("h")
        link.type, link.linkname = tarfile.SYMTYPE, ".git/hooks"
        tar.addfile(link)
    with pytest.raises(KrError):
        c._extract(archive, tmp_path / "dest")


def test_extract_keeps_ordinary_members(tmp_path):
    archive = tmp_path / "a.tar.gz"
    make_tar(archive, [("src/.gitignore", b"x"), ("a.txt", b"1")])
    c._extract(archive, tmp_path / "dest")
    assert (tmp_path / "dest" / "a.txt").read_bytes() == b"1"
    assert (tmp_path / "dest" / "src" / ".gitignore").exists()


def prefix(ctx):
    return c.job_prefix(ctx.cfg.developer, JOB)


def test_logs_prefer_output_final_over_a_stale_mounted_log(ctx, monkeypatch, capsys):
    add_job(ctx)
    p = prefix(ctx)
    use_s3(ctx, monkeypatch, FakeS3({p + "exit_code-live": "0", p + "output.log": "stale\n",
                                     p + "output-final.log": "full\n"}))
    monkeypatch.setattr(ctx, "tool_session", no_session)
    assert c.cmd_logs(ctx, None, True) == 0
    captured = capsys.readouterr()
    assert captured.out == "full\n" and "capped" not in captured.err


def test_logs_fall_back_to_output_log_without_output_final(ctx, monkeypatch, capsys):
    add_job(ctx)
    p = prefix(ctx)
    use_s3(ctx, monkeypatch, FakeS3({p + "exit_code": "0", p + "output.log": "mounted\n"}))
    assert c.cmd_logs(ctx, None, True) == 0
    assert capsys.readouterr().out == "mounted\n"


def test_logs_say_when_output_final_is_a_capped_tail(ctx, monkeypatch, capsys):
    add_job(ctx)
    p = prefix(ctx)
    fake = FakeS3({p + "exit_code-live": "0", p + "output-final.log": "tail\n"})
    original = fake.get_object

    def with_size(Bucket, Key, Range=None):
        reply = original(Bucket, Key, Range)
        if Key.endswith("output-final.log"):
            reply["Metadata"] = {"log-size": str(20 * 1024 * 1024)}
        return reply

    fake.get_object = with_size
    use_s3(ctx, monkeypatch, fake)
    assert c.cmd_logs(ctx, None, True) == 0
    captured = capsys.readouterr()
    assert captured.out == "tail\n" and "capped" in captured.err and "20480 KB" in captured.err
