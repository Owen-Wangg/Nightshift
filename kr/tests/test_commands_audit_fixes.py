"""Regression tests for the fan, status, fetch and stop fixes from the audit of commands.py."""

from __future__ import annotations

import json
import shlex
import tarfile
from pathlib import Path

import pytest
import test_commands as tc
from botocore.exceptions import EndpointConnectionError
from test_commands import BASE, JOB, FakeRemote, FakeS3, fan_file, use_remote, use_s3
from test_cost_controls import Clock, finish

from kiro_remote import commands as c
from kiro_remote.config import KrError

ctx = tc.ctx


def test_fan_timeout_must_be_finite(ctx, tmp_path):
    for bad in (float("nan"), float("inf")):
        with pytest.raises(KrError, match="more than 0 minutes"):
            c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True,
                      timeout_minutes=bad)


def test_a_failed_pass_does_not_count_a_finished_job_twice(ctx, monkeypatch, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote("sess-fan-aaaaaa"))
    s3 = use_s3(ctx, monkeypatch, FakeS3())
    a, b = "j20260101-000000-aaaa", "j20260101-000000-bbbb"
    finish(s3, a, "1")
    real = c._exit_code
    seen = []

    def flaky(ctx_, job_id):
        seen.append(job_id)
        if job_id == b and seen.count(b) == 1:
            raise EndpointConnectionError(endpoint_url="x")  # the first pass dies after job a was read
        return real(ctx_, job_id)

    monkeypatch.setattr(c, "_exit_code", flaky)
    Clock(monkeypatch, lambda n, clock: finish(s3, b, "0"))
    assert c._stop_when_done(ctx, remote, [a, b], 10) == 1
    assert "1 failed" in capsys.readouterr().err


def test_fan_with_no_started_job_does_not_wait_or_stop(ctx, monkeypatch, tmp_path, capsys):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    remote.start_many_errors = {"0": "no"}
    monkeypatch.setattr(c, "_stop_when_done", lambda *a: pytest.fail("must not wait"))
    with pytest.raises(KrError, match="did not start"):
        c.cmd_fan(ctx, fan_file(tmp_path, "a\n"), "o/r", None, None, False, stop_when_done=True)
    assert not remote.stopped
    assert "nothing to wait for" in capsys.readouterr().err


def spec(**extra):
    return json.dumps({"mode": "run", "prompt": "p", "repo": {"slug": "o/r"}, **extra})


def test_status_skips_folders_without_a_spec_and_keeps_twenty_real_jobs(ctx, monkeypatch, capsys):
    objects = {}
    for day in range(1, 21):
        job = f"j202601{day:02d}-000000-aaaa"
        objects[f"{BASE}{job}/spec.json"] = spec()
        objects[f"{BASE}{job}/started_at"] = f"2026-01-{day:02d}T00:00:00Z"
        objects[f"{BASE}{job}/exit_code"] = "0"
    for day in range(21, 26):  # newer, but empty folders
        objects[f"{BASE}j202601{day:02d}-000000-bbbb/log"] = "x"
    use_s3(ctx, monkeypatch, FakeS3(objects))
    assert c.cmd_status(ctx) == 0
    rows = capsys.readouterr().out.splitlines()[1:]
    assert len(rows) == 20 and all("bbbb"[-4:] not in r.split()[0] for r in rows)


def test_status_survives_a_spec_that_is_not_an_object(ctx, monkeypatch, capsys):
    objects = {f"{BASE}{JOB}/spec.json": spec(repo="oops"), f"{BASE}j20250101-000000-cccc/spec.json": "[1]",
               f"{BASE}{JOB}/exit_code": "0"}
    use_s3(ctx, monkeypatch, FakeS3(objects))
    assert c.cmd_status(ctx) == 0
    assert JOB[-4:] in capsys.readouterr().out


def test_an_unparseable_heartbeat_falls_back_to_the_file_time(monkeypatch):
    s3 = FakeS3({f"{BASE}{JOB}/spec.json": spec(), f"{BASE}{JOB}/heartbeat": "garbage"})
    s3.modified = 1_000_000.0
    row = c._job_from_s3(s3, "b", f"{BASE}{JOB}/", 1_000_010.0)
    assert row["state"] == "running"


def test_age_is_never_negative():
    assert c._age("2999-01-01T00:00:00Z") == "0m"


def test_fetch_puts_a_separator_before_the_paths():
    calls = []

    class Remote:
        def run_json(self, command):
            calls.append(command)
            return {}

    class Ctx:
        class cfg:
            developer = "dev"

    c._download_and_extract, saved = (lambda *a: None), c._download_and_extract
    try:
        c._fetch(Ctx(), Remote(), "j1", ["-notes.txt"], Path("."))
    finally:
        c._download_and_extract = saved
    assert shlex.split(calls[0])[-2:] == ["--", "-notes.txt"]


def test_a_failed_unpack_keeps_the_archive_in_s3(ctx, tmp_path):
    s3 = ctx.boto_mock.client.return_value
    s3.download_file.side_effect = lambda bucket, key, target: Path(target).write_bytes(b"not a tar")
    with pytest.raises(KrError, match="Couldn't download or unpack"):
        c._fetch(ctx, FakeRemote(json_replies=[{}]), JOB, ["a"], tmp_path / "dest")
    s3.delete_object.assert_not_called()


def _legacy_archive(path: Path, entries) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, link in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = link
            tar.addfile(info)


def test_legacy_extraction_allows_links_inside_dest_and_refuses_those_outside(tmp_path):
    archive = tmp_path / "a.tar.gz"
    _legacy_archive(archive, [("d", tarfile.DIRTYPE, ""), ("d/in", tarfile.SYMTYPE, "../d")])
    c._extract(archive, tmp_path / "ok")  # real tarfile: data_filter path
    root = (tmp_path / "ok").resolve()
    inside = tarfile.TarInfo("d/in")
    inside.type, inside.linkname = tarfile.SYMTYPE, "other"
    outside = tarfile.TarInfo("d/out")
    outside.type, outside.linkname = tarfile.SYMTYPE, "../../etc"
    assert not c._link_escapes(root, inside) and c._link_escapes(root, outside)


def test_stop_reports_any_error_from_the_session(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-aaaaaa")
    remote = FakeRemote("sess-aaaaaa")
    remote.stop = lambda: (_ for _ in ()).throw(KrError("boom"))
    monkeypatch.setattr(ctx, "remote", lambda sid: remote)
    assert c.cmd_stop(ctx, None) == 1
    assert "boom" in capsys.readouterr().err
