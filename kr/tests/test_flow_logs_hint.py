"""kr logs: an expired AWS login prints only the login hint, other S3 errors keep the old message."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, SSOTokenLoadError

from kiro_remote import commands as c
from kiro_remote.config import Config, JobRecord, KrError

JOB = "20260101-000000-abcd"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
           bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    context = c.Context()
    context.state.add_job(JobRecord(id=JOB, session="sess-0123456789", mode="run", repo="o/r", summary="s",
                                    started=time.time()))
    return context


def _fail_with(ctx, monkeypatch, error):
    s3 = MagicMock()
    s3.get_object.side_effect = error
    monkeypatch.setattr(ctx, "s3", lambda: s3)


def test_expired_login_prints_only_the_login_hint(ctx, monkeypatch, capsys):
    _fail_with(ctx, monkeypatch, SSOTokenLoadError(error_msg="Error loading SSO Token: expired"))
    with pytest.raises(KrError) as raised:  # raised, so main prints the hint once; the session path would fail too
        c._logs_from_s3(ctx, JOB)
    err = str(raised.value) + capsys.readouterr().err
    assert "aws sso login" in err
    assert "Couldn't read the log from S3" not in err
    assert "Error loading SSO Token" not in err


def test_other_s3_errors_keep_the_current_message(ctx, monkeypatch, capsys):
    _fail_with(ctx, monkeypatch, ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetObject"))
    assert c._logs_from_s3(ctx, JOB) is None
    assert "Couldn't read the log from S3" in capsys.readouterr().err
