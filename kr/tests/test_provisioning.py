"""Tests for setting up AWS (provisioning.py) and the CloudFormation templates, with boto3 faked."""

from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from kiro_remote import provisioning as p
from kiro_remote.config import Config, KrError

TEMPLATES = Path(p.__file__).parent / "templates"


class FakeCloudFormation:
    def __init__(self, status=None, parameters=(), tags=None):
        self.status, self.parameters, self.tags = status, list(parameters), tags or {}
        self.calls: list[tuple[str, dict]] = []
        self.exceptions = types.SimpleNamespace(ClientError=ClientError)
        self.get_waiter = lambda name: types.SimpleNamespace(wait=lambda **kw: self.calls.append(("wait", kw)))

    def describe_stacks(self, StackName):
        if self.status is None:
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack {StackName} does not exist"}},
                              "DescribeStacks")
        return {"Stacks": [{"StackStatus": self.status, "Parameters": [{"ParameterKey": k} for k in self.parameters],
                            "Tags": [{"Key": k, "Value": v} for k, v in self.tags.items()]}]}

    def delete_stack(self, **kw):
        self.calls.append(("delete_stack", kw))
        self.status = None

    def create_stack(self, **kw):
        self.calls.append(("create_stack", kw))

    def update_stack(self, **kw):
        self.calls.append(("update_stack", kw))


def session_with(**clients):
    session = MagicMock()
    session.region_name = "ca-central-1"
    session.client.side_effect = lambda name, **kw: clients[name]
    return session


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(p, "_wait", lambda *a, **k: None)
    monkeypatch.setattr(p, "stack_outputs", lambda *a, **k: {"RuntimeArn": "arn:x/rt-1"})


def call(cf, name):
    return next(args for what, args in cf.calls if what == name)


# ------------------------------------------------------------------ names


def test_names_that_reduce_to_nothing_are_rejected():
    for raw in ("日本語", "---", "", "@@"):
        with pytest.raises(KrError, match="Pass --name"):
            p.sanitize_name(raw)


# ------------------------------------------------------------------ deploy_stack


@pytest.mark.parametrize("status", ["CREATE_IN_PROGRESS", "UPDATE_IN_PROGRESS", "REVIEW_IN_PROGRESS"])
def test_deploy_refuses_a_stack_that_is_busy(status):
    with pytest.raises(KrError, match="Wait for it"):
        p.deploy_stack(session_with(cloudformation=FakeCloudFormation(status)), "s", "{}", {}, {})


@pytest.mark.parametrize("status", ["ROLLBACK_FAILED", "DELETE_FAILED", "UPDATE_ROLLBACK_FAILED"])
def test_deploy_explains_stacks_that_need_a_person(status):
    with pytest.raises(KrError, match="needs a person"):
        p.deploy_stack(session_with(cloudformation=FakeCloudFormation(status)), "s", "{}", {}, {})


@pytest.mark.parametrize("status", ["ROLLBACK_COMPLETE", "CREATE_FAILED"])
def test_failed_first_deploys_are_cleaned_up_and_retried(status):
    cf, cleaned = FakeCloudFormation(status), []
    p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {"Prefix": "kr", "VpcCidr": None}, {},
                   after_delete=lambda: cleaned.append(True))
    names = [what for what, _ in cf.calls]
    assert names == ["delete_stack", "wait", "create_stack"] and cleaned == [True]
    # No previous stack: a "keep current" parameter falls back to the template default.
    assert call(cf, "create_stack")["Parameters"] == [{"ParameterKey": "Prefix", "ParameterValue": "kr"}]


def test_update_keeps_known_parameters_and_skips_ones_the_stack_never_had():
    cf = FakeCloudFormation("UPDATE_COMPLETE", parameters=["Prefix", "VpcCidr"])
    p.deploy_stack(session_with(cloudformation=cf), "s", "{}",
                   {"Prefix": "kr", "VpcCidr": None, "NewParameter": None, "ImageUri": "img:2"}, {})
    assert call(cf, "update_stack")["Parameters"] == [
        {"ParameterKey": "Prefix", "ParameterValue": "kr"},
        {"ParameterKey": "VpcCidr", "UsePreviousValue": True},
        {"ParameterKey": "ImageUri", "ParameterValue": "img:2"},
    ]


def test_deploy_base_keeps_the_network_settings_it_was_created_with(monkeypatch):
    seen = {}
    monkeypatch.setattr(p, "deploy_stack", lambda session, stack, template, params, tags, **kw:
                        seen.update(params=params) or {"BucketName": "b"})
    sts = MagicMock()
    sts.get_caller_identity.return_value = {"Account": "123456789012"}
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(sts=sts))
    p.admin_deploy_base(None, None, "kr")
    assert seen["params"] == {"Prefix": "kr", "VpcCidr": None, "LogRetentionDays": None}


# ------------------------------------------------------------------ leftover bucket


def test_leftover_bucket_is_removed_only_when_empty():
    s3 = MagicMock()
    s3.exceptions.ClientError = ClientError
    s3.list_object_versions.return_value = {}
    p._remove_empty_bucket(session_with(s3=s3), "bkt")
    s3.delete_bucket.assert_called_once_with(Bucket="bkt")

    s3 = MagicMock()
    s3.list_object_versions.return_value = {"Versions": [{"Key": "a"}]}
    with pytest.raises(KrError, match="contains data"):
        p._remove_empty_bucket(session_with(s3=s3), "bkt")
    s3.delete_bucket.assert_not_called()


# ------------------------------------------------------------------ who owns a name


def sts_as(session_name):
    sts = MagicMock()
    sts.get_caller_identity.return_value = {"Arn": f"arn:aws:sts::1:assumed-role/Role/{session_name}"}
    return sts


NAMES = p.Names("kr", "jane-doe")


def test_a_free_name_is_fine():
    p.check_name_is_yours(session_with(cloudformation=FakeCloudFormation(None), sts=sts_as("jane-doe")), NAMES, False)


def test_a_name_owned_by_someone_else_is_refused_and_can_be_taken_over():
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe"})
    session = session_with(cloudformation=cf, sts=sts_as("jane-doe"))
    with pytest.raises(KrError, match="belongs to another person"):
        p.check_name_is_yours(session, NAMES, False)
    p.check_name_is_yours(session, NAMES, True)


def test_the_owner_can_onboard_again():
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe"})
    p.check_name_is_yours(session_with(cloudformation=cf, sts=sts_as("Jane.Doe")), NAMES, False)


def test_an_untagged_stack_is_only_reused_from_the_machine_that_set_it_up(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    session = session_with(cloudformation=FakeCloudFormation("CREATE_COMPLETE"), sts=sts_as("x"))
    with pytest.raises(KrError, match="no owner record"):
        p.check_name_is_yours(session, NAMES, False)
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="j", bucket="b",
           runtime_arn="a", stack="kr-dev-jane-doe").save()
    p.check_name_is_yours(session, NAMES, False)


def test_updates_keep_the_stack_owner(monkeypatch):
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe", "Project": "kr"})
    seen = {}
    monkeypatch.setattr(p, "deploy_stack", lambda session, stack, template, params, tags, **kw:
                        seen.update(tags=tags) or {"RuntimeArn": "arn:x/rt-1"})
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: True)
    p._deploy_developer(session_with(cloudformation=cf, sts=sts_as("someone-else")), NAMES, {})
    assert seen["tags"][p.IDENTITY_TAG] == "Jane.Doe"


# ------------------------------------------------------------------ log retention


def logs_client(groups):
    logs = MagicMock()
    logs.exceptions.ClientError = ClientError
    logs.describe_log_groups.return_value = {"logGroups": groups}
    return logs


def test_log_retention_is_set_once_the_group_exists():
    arn = "arn:aws:bedrock-agentcore:ca-central-1:1:runtime/kr_jane-AbC"
    group = "/aws/bedrock-agentcore/runtimes/kr_jane-AbC-DEFAULT"
    logs = logs_client([{"logGroupName": group}])
    assert p.ensure_log_retention(session_with(logs=logs), arn)
    logs.put_retention_policy.assert_called_once_with(logGroupName=group, retentionInDays=30)

    logs = logs_client([{"logGroupName": group, "retentionInDays": 30}])
    assert p.ensure_log_retention(session_with(logs=logs), arn)
    logs.put_retention_policy.assert_not_called()

    assert not p.ensure_log_retention(session_with(logs=logs_client([])), arn)  # no session has run yet


# ------------------------------------------------------------------ offboard


def test_offboard_reports_every_failure_and_keeps_local_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    cfg = Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="j",
                 bucket="bkt", runtime_arn="arn:x:runtime/kr_jane_doe-AbC", stack="kr-dev-jane-doe")
    cfg.save()
    (tmp_path / "state.json").write_text("{}")
    cf = FakeCloudFormation("CREATE_COMPLETE")
    control = MagicMock()
    control.exceptions.ResourceNotFoundException = type("NotFound", (Exception,), {})
    control.delete_api_key_credential_provider.side_effect = RuntimeError("access denied")
    s3 = MagicMock()
    s3.get_paginator.return_value.paginate.return_value = [{"Versions": [{"Key": "a", "VersionId": "1"}]}]
    s3.delete_objects.return_value = {"Errors": [{"Key": "a", "Code": "AccessDenied", "Message": "no"}]}
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(
        cloudformation=cf, **{"bedrock-agentcore-control": control, "s3": s3}))

    assert p.cmd_offboard(None, None, True, True) == 1
    assert (tmp_path / "config.json").exists() and (tmp_path / "state.json").exists()
    # It kept going after the failures: both identities were still deleted.
    deleted = [c.kwargs["name"] for c in control.delete_workload_identity.call_args_list]
    assert deleted == ["kr-jane-doe", "kr_jane_doe-AbC"]
    err = capsys.readouterr().err
    assert "could not be deleted" in err and "incomplete" in err


def test_offboard_removes_local_settings_when_everything_worked(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="j", bucket="bkt",
           runtime_arn="arn:x:runtime/kr_jane_doe-AbC", stack="kr-dev-jane-doe").save()
    control = MagicMock()
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(
        cloudformation=FakeCloudFormation(None), **{"bedrock-agentcore-control": control}))
    assert p.cmd_offboard(None, None, False, True) == 0
    assert not (tmp_path / "config.json").exists()


# ------------------------------------------------------------------ templates


def test_developer_template_scopes_the_shared_file_system_to_the_developers_access_point():
    text = (TEMPLATES / "developer.yaml").read_text()
    block = text.split("Sid: S3FilesMountOwnAccessPointOnly")[1].split("- Sid:")[0]
    for action in ("s3files:ClientMount", "s3files:ClientWrite", "s3files:ClientRootAccess"):
        assert action in block
    assert "s3files:AccessPointArn: !GetAtt AccessPoint.AccessPointArn" in block
    # The Client* actions appear nowhere outside the conditioned statement.
    assert text.count("s3files:ClientMount") == 1


def test_developer_secret_patterns_cannot_match_another_developers_secrets():
    text = (TEMPLATES / "developer.yaml").read_text()
    secrets = [line for line in text.splitlines() if "apikey/${Prefix}-${DeveloperName}-" in line and "secret:" in line]
    assert len(secrets) == 2 and all(line.rstrip('"').endswith("-????????-??????") for line in secrets)


def test_image_registry_keeps_enough_builds_for_pinned_runtimes():
    text = (TEMPLATES / "base.yaml").read_text()
    assert '"countNumber": 100' in text and '"countNumber": 20}' not in text


def test_secret_patterns_match_real_token_vault_names_and_nothing_longer():
    from fnmatch import fnmatchcase

    text = (TEMPLATES / "developer.yaml").read_text()
    lines = [line for line in text.splitlines() if "apikey/${Prefix}-${DeveloperName}-" in line and "secret:" in line]
    patterns = [line.split("apikey/")[1].rstrip('"') for line in lines]
    assert len(patterns) == 2

    def allowed(developer: str, secret: str) -> bool:
        return any(fnmatchcase(secret, p.replace("${Prefix}", "kr").replace("${DeveloperName}", developer))
                   for p in patterns)

    # Names Token Vault really produced: <provider>-<8 characters>-<6 characters>.
    assert allowed("jane-doe", "kr-jane-doe-kiro-a1b2c3d4-AbCdEf")
    assert allowed("jane-doe", "kr-jane-doe-github-e5f6a7b8-GhIjKl")
    # Developer "bob" must not reach the secrets of developer "bob-kiro" (or "bob-github").
    assert allowed("bob", "kr-bob-kiro-a1b2c3d4-AbCdEf")
    assert not allowed("bob", "kr-bob-kiro-kiro-a1b2c3d4-AbCdEf")
    assert not allowed("bob", "kr-bob-kiro-github-a1b2c3d4-AbCdEf")

def test_developer_template_has_no_efs_grants_or_trust():
    # Tested in a throwaway stack: the S3 Files mount works without them.
    text = (TEMPLATES / "developer.yaml").read_text()
    assert "elasticfilesystem" not in text

def test_aws_access_is_off_by_default_and_only_adds_view_only_access():
    text = (TEMPLATES / "developer.yaml").read_text()
    assert "AwsAccess:" in text and "Default: none" in text
    assert "AllowedValues: [none, view]" in text
    # The managed policy is attached only under the AwsView condition, never unconditionally.
    assert text.count("policy/job-function/ViewOnlyAccess") == 1
    assert "AwsView" in text.split("ManagedPolicyArns:")[1].split("Policies:")[0]
    # With view access, the role must not be able to list other developers' folders.
    guard = text.split("AwsViewGuard:")[1].split("Runtime:")[0]
    assert "Effect: Deny" in guard and "s3:ListBucket" in guard and "StringNotLike" in guard


def test_onboard_and_upgrade_accept_aws_access():
    from kiro_remote.cli import _parser

    parser = _parser()
    assert parser.parse_args(["onboard"]).aws_access == "none"
    assert parser.parse_args(["onboard", "--aws-access", "view"]).aws_access == "view"
    assert parser.parse_args(["upgrade"]).aws_access is None  # keep the stack's current setting
    assert parser.parse_args(["upgrade", "--aws-access", "none"]).aws_access == "none"
    with pytest.raises(SystemExit):
        parser.parse_args(["upgrade", "--aws-access", "admin"])


def test_runtime_env_no_longer_lists_the_removed_gateway():
    assert "GATEWAY_URL" not in (TEMPLATES / "developer.yaml").read_text()
