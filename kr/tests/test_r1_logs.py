"""r1-logs: kr cancel skips the shell when S3 has the exit code; kr logs settles in 0.5 s rounds."""

from __future__ import annotations

import io
import time
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from kiro_remote import commands as c
from kiro_remote import extras
from kiro_remote.config import Config, JobRecord

JOB = "20260101-000000-abcd"


def _missing():
    return ClientError({"Error": {"Code": "NoSuchKey", "Message": "x"}}, "GetObject")


class FakeS3:
    def __init__(self, objects, logs=None):
        self.objects, self.logs = objects, list(logs or [])
        self.calls = []

    def get_object(self, Bucket, Key):
        name = Key.rsplit("/", 1)[-1]
        self.calls.append(name)
        if name == "output.log" and self.logs:
            body = self.logs.pop(0) if len(self.logs) > 1 else self.logs[0]
        elif name in self.objects:
            body = self.objects[name]
        else:
            raise _missing()
        return {"Body": io.BytesIO(body.encode()), "LastModified": datetime.now(timezone.utc), "Metadata": {}}


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    context = c.Context()
    context.state.add_job(JobRecord(id=JOB, session="sess-0123456789", mode="run", repo="o/r", summary="s",
                                    started=time.time()))
    return context


def test_cancel_finished_in_s3_opens_no_shell(ctx, monkeypatch, capsys):
    monkeypatch.setattr(extras, "_exit_code_in_s3", lambda *a: True)
    monkeypatch.setattr("kiro_remote.sessions.session_ended", lambda *a: False)
    ctx.tool_session = MagicMock(side_effect=AssertionError("shell opened"))
    assert extras.cmd_cancel(ctx, JOB) == 0
    captured = capsys.readouterr()
    assert "had already finished" in captured.out + captured.err


def test_exit_code_in_s3_true_and_false(ctx, monkeypatch):
    monkeypatch.setattr(ctx, "s3", lambda: FakeS3({"exit_code": "0\n"}))
    assert extras._exit_code_in_s3(ctx, JOB) is True
    monkeypatch.setattr(ctx, "s3", lambda: FakeS3({}))
    assert extras._exit_code_in_s3(ctx, JOB) is False
    bad = MagicMock()
    bad.get_object.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "GetObject")
    monkeypatch.setattr(ctx, "s3", lambda: bad)
    assert extras._exit_code_in_s3(ctx, JOB) is False


def test_settle_rounds_are_short_and_stop_when_reads_agree(ctx, monkeypatch, capsys):
    s3 = FakeS3({"exit_code": "0\n"}, logs=["a", "ab", "ab"])
    monkeypatch.setattr(ctx, "s3", lambda: s3)
    sleeps = []
    monkeypatch.setattr(c.time, "sleep", sleeps.append)
    assert c._logs_from_s3(ctx, JOB) == 0
    assert sleeps == [0.5, 0.5]
    assert capsys.readouterr().out == "ab"


def test_worst_case_is_still_nine_seconds():
    assert c.LOG_SETTLE_SECONDS * c.LOG_SETTLE_ROUNDS == 9


def test_final_log_skips_settling(ctx, monkeypatch, capsys):
    s3 = FakeS3({"exit_code": "0\n", "output-final.log": "done"})
    monkeypatch.setattr(ctx, "s3", lambda: s3)
    monkeypatch.setattr(c.time, "sleep", lambda s: pytest.fail("slept"))
    assert c._logs_from_s3(ctx, JOB) == 0
    assert capsys.readouterr().out == "done"
