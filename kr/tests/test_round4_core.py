"""Round 4 fixes in kr's core modules: doctor overrides, bucket and stack errors, image zip."""

from __future__ import annotations

import time
import zipfile
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, NoCredentialsError
from test_doctor import RUNTIME_ARN, FakeSession, Stub, good_clients
from test_provisioning import REAL_WAIT, WaitingCloudFormation, session_with

from kiro_remote import doctor
from kiro_remote import provisioning as p
from kiro_remote.config import Config, KrError


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile="dev", region="ca-central-1", prefix="kr", developer="alice", github_user="Alice",
           bucket="kr-bucket", runtime_arn=RUNTIME_ARN, stack="kr-alice").save()
    holder = {"clients": good_clients(), "seen": []}
    monkeypatch.setattr(doctor, "make_session", lambda profile, region: holder["seen"].append((profile, region))
                        or FakeSession(holder["clients"]))
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/git")
    return holder


def test_profile_and_region_flags_override_the_saved_ones(env):
    doctor.run_doctor(True, "other", "us-east-1")
    doctor.run_doctor(True)
    assert env["seen"] == [("other", "us-east-1"), ("dev", "ca-central-1")]


def test_a_runtime_lookup_with_a_missing_login_says_to_sign_in(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=NoCredentialsError())
    doctor.run_doctor(True)
    out = capsys.readouterr().out
    assert "aws sso login --profile dev" in out and "Run `kr onboard` again" not in out


def test_a_leftover_bucket_with_an_access_error_is_reported_not_ignored():
    s3 = MagicMock()
    s3.exceptions.ClientError = ClientError
    s3.list_object_versions.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "x")
    with pytest.raises(KrError, match="Couldn't check the leftover bucket bkt"):
        p._remove_empty_bucket(session_with(s3=s3), "bkt")
    s3.delete_bucket.assert_not_called()


def test_wait_stops_when_the_stack_disappears(monkeypatch):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)

    class Gone(WaitingCloudFormation):
        def describe_stacks(self, StackName):
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack {StackName} does not exist"}},
                              "DescribeStacks")

    with pytest.raises(KrError, match="no longer exists"):
        REAL_WAIT(Gone([], []), "s", time.time())


def test_image_zip_skips_symlinks(tmp_path):
    src = tmp_path / "src"
    (src / "steering").mkdir(parents=True)
    (src / "Dockerfile").write_text("x")
    secret = tmp_path / "secret.txt"
    secret.write_text("s")
    try:
        (src / "steering" / "link.md").symlink_to(secret)
    except OSError:
        pytest.skip("symlinks not available")
    target = tmp_path / "out.zip"
    assert p._zip_image_source(src, target) == 1
    assert zipfile.ZipFile(target).namelist() == ["Dockerfile"]
