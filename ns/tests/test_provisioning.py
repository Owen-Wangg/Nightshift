"""Tests for setting up AWS (provisioning.py) and the CloudFormation templates, with boto3 faked."""

from __future__ import annotations

import re
import time
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from nightshift import provisioning as p
from nightshift.config import Config, NsError

TEMPLATES = Path(p.__file__).parent / "templates"
REAL_STACK_OUTPUTS, REAL_WAIT = p.stack_outputs, p._wait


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
        with pytest.raises(NsError, match="Pass --name"):
            p.sanitize_name(raw)


# ------------------------------------------------------------------ deploy_stack


@pytest.mark.parametrize("status", ["CREATE_IN_PROGRESS", "UPDATE_IN_PROGRESS", "REVIEW_IN_PROGRESS"])
def test_deploy_refuses_a_stack_that_is_busy(status):
    with pytest.raises(NsError, match="Wait for it"):
        p.deploy_stack(session_with(cloudformation=FakeCloudFormation(status)), "s", "{}", {}, {})


@pytest.mark.parametrize("status", ["ROLLBACK_FAILED", "DELETE_FAILED", "UPDATE_ROLLBACK_FAILED"])
def test_deploy_explains_stacks_that_need_a_person(status):
    with pytest.raises(NsError, match="needs a person"):
        p.deploy_stack(session_with(cloudformation=FakeCloudFormation(status)), "s", "{}", {}, {})


@pytest.mark.parametrize("status", ["ROLLBACK_COMPLETE", "CREATE_FAILED"])
def test_failed_first_deploys_are_cleaned_up_and_retried(status):
    cf, cleaned = FakeCloudFormation(status), []
    p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {"Prefix": "ns", "VpcCidr": None}, {},
                   after_delete=lambda: cleaned.append(True))
    names = [what for what, _ in cf.calls]
    assert names == ["delete_stack", "wait", "create_stack"] and cleaned == [True]
    # No previous stack: a "keep current" parameter falls back to the template default.
    assert call(cf, "create_stack")["Parameters"] == [{"ParameterKey": "Prefix", "ParameterValue": "ns"}]


def test_update_keeps_known_parameters_and_skips_ones_the_stack_never_had():
    cf = FakeCloudFormation("UPDATE_COMPLETE", parameters=["Prefix", "VpcCidr"])
    p.deploy_stack(session_with(cloudformation=cf), "s", "{}",
                   {"Prefix": "ns", "VpcCidr": None, "NewParameter": None, "ImageUri": "img:2"}, {})
    assert call(cf, "update_stack")["Parameters"] == [
        {"ParameterKey": "Prefix", "ParameterValue": "ns"},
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
    monkeypatch.setattr(p, "activate_cost_tags", lambda session: True)
    p.admin_deploy_base(None, None, "ns")
    assert seen["params"] == {"Prefix": "ns", "VpcCidr": None, "LogRetentionDays": None}


# ------------------------------------------------------------------ leftover bucket


def test_leftover_bucket_is_removed_only_when_empty():
    s3 = MagicMock()
    s3.exceptions.ClientError = ClientError
    s3.list_object_versions.return_value = {}
    p._remove_empty_bucket(session_with(s3=s3), "bkt")
    s3.delete_bucket.assert_called_once_with(Bucket="bkt")

    s3 = MagicMock()
    s3.list_object_versions.return_value = {"Versions": [{"Key": "a"}]}
    with pytest.raises(NsError, match="contains data"):
        p._remove_empty_bucket(session_with(s3=s3), "bkt")
    s3.delete_bucket.assert_not_called()


# ------------------------------------------------------------------ who owns a name


def sts_as(session_name):
    sts = MagicMock()
    sts.get_caller_identity.return_value = {"Arn": f"arn:aws:sts::1:assumed-role/Role/{session_name}"}
    return sts


NAMES = p.Names("ns", "jane-doe")


def test_a_free_name_is_fine():
    cf = FakeCloudFormation(None)
    assert p.check_name_is_yours(session_with(cloudformation=cf, sts=sts_as("jane-doe")), NAMES, False) is None
    assert cf.calls == []  # nothing exists, so nothing was looked up or touched


def test_a_name_owned_by_someone_else_is_refused_and_can_be_taken_over():
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe"})
    session = session_with(cloudformation=cf, sts=sts_as("jane-doe"))
    with pytest.raises(NsError, match="belongs to another person"):
        p.check_name_is_yours(session, NAMES, False)
    p.check_name_is_yours(session, NAMES, True)


def test_the_owner_can_onboard_again():
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe"})
    session = session_with(cloudformation=cf, sts=sts_as("Jane.Doe"))
    assert p.check_name_is_yours(session, NAMES, False) is None
    # Another login with the same short name is still refused, so the pass above is the owner check.
    with pytest.raises(NsError, match="belongs to another person"):
        p.check_name_is_yours(session_with(cloudformation=cf, sts=sts_as("someone-else")), NAMES, False)


def test_an_untagged_stack_is_only_reused_from_the_machine_that_set_it_up(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    session = session_with(cloudformation=FakeCloudFormation("CREATE_COMPLETE"), sts=sts_as("x"))
    with pytest.raises(NsError, match="no owner record"):
        p.check_name_is_yours(session, NAMES, False)
    Config(profile=None, region="ca-central-1", prefix="ns", developer="jane-doe", github_user="j", bucket="b",
           runtime_arn="a", stack="ns-dev-jane-doe").save()
    p.check_name_is_yours(session, NAMES, False)


def test_updates_keep_the_stack_owner(monkeypatch):
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "Jane.Doe", "Project": "ns"})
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
    arn = "arn:aws:bedrock-agentcore:ca-central-1:1:runtime/ns_jane-AbC"
    group = "/aws/bedrock-agentcore/runtimes/ns_jane-AbC-DEFAULT"
    logs = logs_client([{"logGroupName": group}])
    assert p.ensure_log_retention(session_with(logs=logs), arn)
    logs.put_retention_policy.assert_called_once_with(logGroupName=group, retentionInDays=30)

    logs = logs_client([{"logGroupName": group, "retentionInDays": 30}])
    assert p.ensure_log_retention(session_with(logs=logs), arn)
    logs.put_retention_policy.assert_not_called()

    assert not p.ensure_log_retention(session_with(logs=logs_client([])), arn)  # no session has run yet


# ------------------------------------------------------------------ offboard


def test_offboard_reports_every_failure_and_keeps_local_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    cfg = Config(profile=None, region="ca-central-1", prefix="ns", developer="jane-doe", github_user="j",
                 bucket="bkt", runtime_arn="arn:x:runtime/ns_jane_doe-AbC", stack="ns-dev-jane-doe")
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
        cloudformation=cf, logs=logs_mock(), **{"bedrock-agentcore-control": control, "s3": s3}))

    assert p.cmd_offboard(None, None, True, True) == 1
    assert (tmp_path / "config.json").exists() and (tmp_path / "state.json").exists()
    # It kept going after the failures: both identities were still deleted.
    deleted = [c.kwargs["name"] for c in control.delete_workload_identity.call_args_list]
    assert deleted == ["ns-jane-doe", "ns_jane_doe-AbC"]
    err = capsys.readouterr().err
    assert "could not be deleted" in err and "incomplete" in err


def test_offboard_removes_local_settings_when_everything_worked(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="ns", developer="jane-doe", github_user="j", bucket="bkt",
           runtime_arn="arn:x:runtime/ns_jane_doe-AbC", stack="ns-dev-jane-doe").save()
    control = MagicMock()
    control.list_tags_for_resource.return_value = {"tags": {p.IDENTITY_TAG: "jane-doe"}}
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(
        cloudformation=FakeCloudFormation(None), logs=logs_mock(), sts=sts_as("jane-doe"),
        **{"bedrock-agentcore-control": control}))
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
        return any(fnmatchcase(secret, p.replace("${Prefix}", "ns").replace("${DeveloperName}", developer))
                   for p in patterns)

    # Names Token Vault really produced: <provider>-<8 characters>-<6 characters>.
    assert allowed("jane-doe", "ns-jane-doe-kiro-a1b2c3d4-AbCdEf")
    assert allowed("jane-doe", "ns-jane-doe-github-e5f6a7b8-GhIjKl")
    # Developer "bob" must not reach the secrets of developer "bob-kiro" (or "bob-github").
    assert allowed("bob", "ns-bob-kiro-a1b2c3d4-AbCdEf")
    assert not allowed("bob", "ns-bob-kiro-kiro-a1b2c3d4-AbCdEf")
    assert not allowed("bob", "ns-bob-kiro-github-a1b2c3d4-AbCdEf")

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
    from nightshift.cli import _parser

    parser = _parser()
    assert parser.parse_args(["onboard"]).aws_access == "none"
    assert parser.parse_args(["onboard", "--aws-access", "view"]).aws_access == "view"
    assert parser.parse_args(["upgrade"]).aws_access is None  # keep the stack's current setting
    assert parser.parse_args(["upgrade", "--aws-access", "none"]).aws_access == "none"
    with pytest.raises(SystemExit):
        parser.parse_args(["upgrade", "--aws-access", "admin"])


def test_runtime_env_no_longer_lists_the_removed_gateway():
    assert "GATEWAY_URL" not in (TEMPLATES / "developer.yaml").read_text()


# ------------------------------------------------------------------ stack outputs and waiting


def test_stack_outputs_maps_keys_to_values():
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.describe_stacks = lambda StackName: {"Stacks": [{"StackStatus": "UPDATE_ROLLBACK_COMPLETE",
                                                         "Outputs": [{"OutputKey": "A", "OutputValue": "1"}]}]}
    assert REAL_STACK_OUTPUTS(session_with(cloudformation=cf), "s") == {"A": "1"}


def test_stack_outputs_explains_a_missing_or_unfinished_stack():
    with pytest.raises(NsError, match="doesn't exist in ca-central-1"):
        REAL_STACK_OUTPUTS(session_with(cloudformation=FakeCloudFormation(None)), "s")
    with pytest.raises(NsError, match="is CREATE_IN_PROGRESS"):
        REAL_STACK_OUTPUTS(session_with(cloudformation=FakeCloudFormation("CREATE_IN_PROGRESS")), "s")


def test_other_cloudformation_errors_are_not_hidden():
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.describe_stacks = MagicMock(side_effect=ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "x"))
    with pytest.raises(ClientError):
        REAL_STACK_OUTPUTS(session_with(cloudformation=cf), "s")
    with pytest.raises(ClientError):
        p._stack_status(cf, "s")


def test_update_with_no_changes_returns_the_current_outputs(capsys):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.update_stack = MagicMock(side_effect=ClientError(
        {"Error": {"Code": "ValidationError", "Message": "No updates are to be performed."}}, "UpdateStack"))
    assert p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {}, {}) == {"RuntimeArn": "arn:x/rt-1"}
    assert "Already up to date" in capsys.readouterr().err


def test_update_errors_other_than_no_changes_are_raised():
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.update_stack = MagicMock(side_effect=ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "x"))
    with pytest.raises(ClientError):
        p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {}, {})


def test_a_new_stack_is_created_with_tags_and_rollback_on_failure():
    cf = FakeCloudFormation(None)
    p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {}, {"Project": "ns"})
    args = call(cf, "create_stack")
    assert args["OnFailure"] == "ROLLBACK" and args["Tags"] == [{"Key": "Project", "Value": "ns"}]


class WaitingCloudFormation:
    def __init__(self, statuses, events):
        self.statuses, self.events = list(statuses), events

    exceptions = types.SimpleNamespace(ClientError=ClientError)

    def describe_stack_events(self, StackName):
        return {"StackEvents": self.events}

    def describe_stacks(self, StackName):
        return {"Stacks": [{"StackStatus": self.statuses.pop(0)}]}


def stack_event(event_id, resource, status, reason=None, age=0):
    import datetime

    return {"EventId": event_id, "LogicalResourceId": resource, "ResourceStatus": status,
            "ResourceStatusReason": reason, "Timestamp": datetime.datetime.now() - datetime.timedelta(seconds=age)}


def test_wait_prints_progress_and_finishes_on_a_complete_stack(monkeypatch, capsys):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    cf = WaitingCloudFormation(["CREATE_IN_PROGRESS", "CREATE_COMPLETE"], [
        stack_event("2", "Role", "CREATE_COMPLETE"), stack_event("1", "Old", "CREATE_COMPLETE", age=3600),
        stack_event("3", "Other", "CREATE_IN_PROGRESS")])
    REAL_WAIT(cf, "s", time.time())
    err = capsys.readouterr().err
    assert "Role CREATE_COMPLETE" in err and "Old" not in err and "Other" not in err and "Done in" in err


def test_wait_reports_failed_resources_and_a_failed_stack(monkeypatch, capsys):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    cf = WaitingCloudFormation(["ROLLBACK_COMPLETE"], [stack_event("1", "Runtime", "CREATE_FAILED", "bad image")])
    with pytest.raises(NsError, match="ended in ROLLBACK_COMPLETE"):
        REAL_WAIT(cf, "s", time.time())
    assert "Runtime CREATE_FAILED: bad image" in capsys.readouterr().err


# ------------------------------------------------------------------ leftover bucket and log group errors


def test_a_leftover_bucket_that_cannot_be_inspected_is_left_alone():
    s3 = MagicMock()
    s3.exceptions.ClientError = ClientError
    s3.list_object_versions.side_effect = ClientError({"Error": {"Code": "NoSuchBucket", "Message": "x"}}, "x")
    assert p._remove_empty_bucket(session_with(s3=s3), "bkt") is None
    s3.list_object_versions.assert_called_once_with(Bucket="bkt", MaxKeys=1)
    s3.delete_bucket.assert_not_called()


def test_log_retention_problems_are_reported_not_raised(capsys):
    logs = MagicMock()
    logs.exceptions.ClientError = ClientError
    logs.describe_log_groups.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "x")
    assert not p.ensure_log_retention(session_with(logs=logs), "arn:x:runtime/rt-1")
    assert "Couldn't set log retention" in capsys.readouterr().err


def test_developer_name_comes_from_the_aws_identity():
    assert p.identity_name(session_with(sts=sts_as("Jane.Doe@example.com"))) == "Jane.Doe@example.com"
    assert p.default_developer_name(session_with(sts=sts_as("Jane.Doe@example.com"))) == "jane-doe"
    assert p.sanitize_name("9lives") == "dev-9lives"


# ------------------------------------------------------------------ admin build-image


def test_image_source_must_have_a_dockerfile(tmp_path, monkeypatch):
    with pytest.raises(NsError, match="No Dockerfile"):
        p._find_image_source(str(tmp_path))
    (tmp_path / "Dockerfile").write_text("FROM x")
    assert p._find_image_source(str(tmp_path)) == tmp_path
    monkeypatch.chdir(tmp_path)
    with pytest.raises(NsError, match="Couldn't find the image source"):
        p._find_image_source(None)


def test_image_source_is_found_from_a_subfolder_of_the_repo(tmp_path, monkeypatch):
    (tmp_path / "kiro").mkdir()
    (tmp_path / "kiro" / "Dockerfile").write_text("FROM x")
    (tmp_path / "docs").mkdir()
    monkeypatch.chdir(tmp_path / "docs")
    assert p._find_image_source(None) == tmp_path.resolve() / "kiro"


def test_image_zip_leaves_out_personal_and_generated_files(tmp_path):
    import zipfile

    src = tmp_path / "src"
    (src / "steering").mkdir(parents=True)
    for name in ("Dockerfile", "steering/a.md", "steering/project.md", "x.pyc"):
        (src / name).write_text("x")
    (src / "__pycache__").mkdir()
    (src / "__pycache__" / "m.py").write_text("x")
    target = tmp_path / "out.zip"
    assert p._zip_image_source(src, target) == 2
    assert sorted(zipfile.ZipFile(target).namelist()) == ["Dockerfile", "steering/a.md"]


def build_session(builds, log_events=()):
    codebuild, s3, ssm, logs = MagicMock(), MagicMock(), MagicMock(), MagicMock()
    ssm.exceptions.ParameterNotFound = type("ParameterNotFound", (Exception,), {})
    ssm.get_parameter.side_effect = ssm.exceptions.ParameterNotFound()
    codebuild.start_build.return_value = {"build": {"id": "b1"}}
    codebuild.batch_get_builds.side_effect = [{"builds": [b]} for b in builds]
    logs.get_log_events.return_value = {"events": [{"message": m} for m in log_events]}
    return session_with(codebuild=codebuild, s3=s3, ssm=ssm, logs=logs)


@pytest.fixture
def image_source(tmp_path, monkeypatch):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    monkeypatch.setattr(p, "stack_outputs", lambda *a: {"BucketName": "bkt", "ImageBuildProject": "proj",
                                                         "ImageRepositoryUri": "1.dkr.ecr/ns"})
    src = tmp_path / "kiro"
    (src / "steering").mkdir(parents=True)
    (src / "Dockerfile").write_text("FROM x")
    (src / "steering" / "a.md").write_text("x")
    return src


def test_build_image_publishes_the_new_image_uri(image_source, monkeypatch, capsys):
    session = build_session([{"currentPhase": "BUILD", "buildStatus": "IN_PROGRESS"},
                             {"currentPhase": "COMPLETED", "buildStatus": "SUCCEEDED", "buildNumber": 7}])
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    assert p.admin_build_image(None, None, "ns", str(image_source)) == 0
    session.client("s3").upload_file.assert_called_once()
    assert not list(Path(p.config_dir()).glob("agent-image*.zip"))
    put = session.client("ssm").put_parameter.call_args.kwargs
    assert put["Name"] == "/ns/agent-image-uri" and put["Value"] == "1.dkr.ecr/ns:build-7"
    assert "Published 1.dkr.ecr/ns:build-7" in capsys.readouterr().err


def test_build_image_shows_the_log_tail_when_the_build_fails(image_source, monkeypatch, capsys):
    session = build_session([{"currentPhase": "BUILD", "buildStatus": "FAILED",
                              "logs": {"groupName": "g", "streamName": "s"}}], ["npm ERR!\n"])
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(NsError, match="Image build FAILED"):
        p.admin_build_image(None, None, "ns", str(image_source))
    assert "| npm ERR!" in capsys.readouterr().err
    session.client("ssm").put_parameter.assert_not_called()


def test_build_image_without_logs_still_fails_clearly(image_source, monkeypatch):
    session = build_session([{"currentPhase": "BUILD", "buildStatus": "STOPPED"}])
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(NsError, match="STOPPED"):
        p.admin_build_image(None, None, "ns", str(image_source))


# ------------------------------------------------------------------ keys


class FakeResponse:
    def __init__(self, body, headers=None):
        self.body, self.headers = body, headers or {}

    def read(self, *a):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_github_token_check_returns_login_and_expiry(monkeypatch):
    seen = {}

    def opener(request, timeout):
        seen["auth"] = request.get_header("Authorization")
        return FakeResponse(b'{"login": "jane"}', {"github-authentication-token-expiration": "2030-01-01"})

    monkeypatch.setattr(p.urllib.request, "urlopen", opener)
    assert p.check_github_token("tok") == ("jane", "2030-01-01")
    assert seen["auth"] == "Bearer tok"


def test_github_token_rejection_is_a_clear_error(monkeypatch):
    def opener(request, timeout):
        raise p.urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(p.urllib.request, "urlopen", opener)
    with pytest.raises(NsError, match="HTTP 401"):
        p.check_github_token("bad")


def test_secret_prompt_rejects_empty_input(monkeypatch):
    monkeypatch.setattr(p.getpass, "getpass", lambda prompt: "  ")
    with pytest.raises(NsError, match="Nothing entered"):
        p._ask_secret("Key")
    monkeypatch.setattr(p.getpass, "getpass", lambda prompt: " secret ")
    assert p._ask_secret("Key") == "secret"


def control_client():
    control = MagicMock()
    control.exceptions.ConflictException = type("Conflict", (Exception,), {})
    control.exceptions.ValidationException = type("Validation", (Exception,), {})
    control.exceptions.ResourceNotFoundException = type("NotFound", (Exception,), {})
    return control


def test_store_keys_creates_missing_providers_and_updates_existing_ones(capsys):
    control = control_client()
    control.get_api_key_credential_provider.side_effect = [
        {"credentialProviderArn": "arn:p"}, control.exceptions.ResourceNotFoundException()]
    control.list_tags_for_resource.return_value = {"tags": {"Owner": "jane-doe", p.IDENTITY_TAG: "jane-doe"}}
    p.store_keys(session_with(sts=sts_as("jane-doe"), **{"bedrock-agentcore-control": control}), NAMES,
                 "kiro-key", "gh-token")
    control.update_api_key_credential_provider.assert_called_once_with(name="ns-jane-doe-kiro", apiKey="kiro-key")
    assert control.create_api_key_credential_provider.call_args.kwargs["name"] == "ns-jane-doe-github"
    err = capsys.readouterr().err
    assert "Updated ns-jane-doe-kiro" in err and "Stored ns-jane-doe-github" in err


def test_store_keys_skips_keys_that_were_not_given():
    control = control_client()
    p.store_keys(session_with(**{"bedrock-agentcore-control": control}), NAMES, None, None)
    control.get_api_key_credential_provider.assert_not_called()
    control.create_api_key_credential_provider.assert_not_called()
    control.update_api_key_credential_provider.assert_not_called()
    control.create_workload_identity.assert_called_once()  # the identity itself is still ensured


def test_store_keys_tolerates_an_existing_identity_but_not_other_validation_errors():
    control = control_client()
    control.create_workload_identity.side_effect = control.exceptions.ConflictException()
    p.store_keys(session_with(**{"bedrock-agentcore-control": control}), NAMES, None, None)
    control.create_workload_identity.side_effect = control.exceptions.ValidationException("Name already exists")
    p.store_keys(session_with(**{"bedrock-agentcore-control": control}), NAMES, None, None)
    control.create_workload_identity.side_effect = control.exceptions.ValidationException("bad name")
    with pytest.raises(control.exceptions.ValidationException):
        p.store_keys(session_with(**{"bedrock-agentcore-control": control}), NAMES, None, None)


def test_prompt_keys_reads_the_environment_without_asking(monkeypatch, capsys):
    monkeypatch.setenv("NS_KIRO_API_KEY", "kiro")
    monkeypatch.setenv("NS_GITHUB_TOKEN", "gh")
    monkeypatch.setattr(p, "check_github_token", lambda token, retry="": ("Jane", "2030-01-01"))
    assert p._prompt_keys("someone-else") == ("kiro", "gh", "Jane", "2030-01-01")
    err = capsys.readouterr().err
    assert "expires 2030-01-01" in err and "configured as GitHub user someone-else" in err


def test_prompt_keys_asks_when_the_environment_is_empty(monkeypatch):
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    monkeypatch.delenv("NS_GITHUB_TOKEN", raising=False)
    answers = iter(["kiro", "gh"])
    monkeypatch.setattr(p.getpass, "getpass", lambda prompt: next(answers))
    monkeypatch.setattr(p, "check_github_token", lambda token, retry="": ("jane", None))
    assert p._prompt_keys("jane") == ("kiro", "gh", "jane", None)


def saved_config(**overrides):
    values = {"profile": None, "region": "ca-central-1", "prefix": "ns", "developer": "jane-doe",
              "github_user": "jane", "bucket": "bkt", "runtime_arn": "arn:x:runtime/ns_jane_doe-AbC",
              "stack": "ns-dev-jane-doe"}
    return Config(**{**values, **overrides})


def test_keys_keeps_the_runtime_when_the_github_user_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    stored, deployed = [], []
    monkeypatch.setattr(p, "make_session", lambda *a: session_with())
    monkeypatch.setattr(p, "_prompt_keys", lambda hint, **kw: ("k", "t", "Jane", None))
    monkeypatch.setattr(p, "store_keys", lambda *a: stored.append(a[2:]))
    monkeypatch.setattr(p, "_deploy_developer", lambda *a: deployed.append(a))
    assert p.cmd_keys(None, None) == 0
    assert stored == [("k", "t")] and deployed == []


def test_keys_updates_the_runtime_when_the_github_user_changed(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    deployed = []
    monkeypatch.setattr(p, "make_session", lambda *a: session_with())
    monkeypatch.setattr(p, "_prompt_keys", lambda hint, **kw: ("k", "t", "new-login", None))
    monkeypatch.setattr(p, "store_keys", lambda *a: None)
    monkeypatch.setattr(p, "_deploy_developer", lambda session, names, changes: deployed.append(changes))
    assert p.cmd_keys(None, None) == 0
    assert deployed == [{"GitHubUsername": "new-login"}] and Config.load().github_user == "new-login"


# ------------------------------------------------------------------ onboard


def test_git_config_reads_the_global_value_and_survives_a_missing_git(monkeypatch):
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="Jane Doe\n"))
    assert p._git_config("user.name") == "Jane Doe"
    monkeypatch.setattr(p.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="\n"))
    assert p._git_config("user.name") is None

    def no_git(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(p.subprocess, "run", no_git)
    assert p._git_config("user.name") is None


@pytest.fixture
def onboarding(monkeypatch, tmp_path):
    """Everything cmd_onboard touches, faked. Returns the dict of what it did."""
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    done = {"deploys": [], "stored": [], "retention": 0}
    ssm = MagicMock()
    ssm.exceptions.ParameterNotFound = type("NotFound", (Exception,), {})
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-3"}}
    sts = sts_as("jane-doe")
    sts.get_caller_identity.return_value["Account"] = "123456789012"
    runtimes = MagicMock()
    runtimes.get_paginator.return_value.paginate.return_value = [{"agentRuntimes": []}]
    session = session_with(sts=sts, ssm=ssm, cloudformation=FakeCloudFormation(None),
                           **{"bedrock-agentcore-control": runtimes})
    done["session"], done["ssm"] = session, ssm
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    monkeypatch.setattr(p, "stack_outputs", lambda *a: {"BucketName": "bkt"})
    monkeypatch.setattr(p, "_prompt_keys", lambda hint, **kw: ("kiro", "gh", "jane", None))
    monkeypatch.setattr(p, "store_keys", lambda *a: done["stored"].append(a[2:4]))
    monkeypatch.setattr(p, "check_key_providers", lambda *a: None)
    monkeypatch.setattr(p, "_git_config", lambda key: None)
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: done.__setitem__("retention", done["retention"] + 1))
    monkeypatch.setattr(p, "deploy_stack", lambda session, stack, template, params, tags, **kw:
                        done["deploys"].append((stack, params, tags)) or {"RuntimeArn": "arn:x:runtime/rt-9"})
    return done


def test_onboard_deploys_the_runtime_and_saves_the_settings(onboarding):
    assert p.cmd_onboard("work", None, "ns", None, 2048, 900, False, aws_access="view") == 0
    stack, params, tags = onboarding["deploys"][0]
    assert stack == "ns-dev-jane-doe" and params["ImageUri"] == "img:build-3" and params["AwsAccess"] == "view"
    assert params["GitUserName"] == "jane" and params["GitUserEmail"] == "jane@users.noreply.github.com"
    assert params["MemoryMiB"] == "2048" and params["IdleTimeoutSeconds"] == "900"
    assert tags == {"Project": "ns", "Owner": "jane-doe", p.IDENTITY_TAG: "jane-doe"}
    assert onboarding["stored"] == [("kiro", "gh")] and onboarding["retention"] == 1
    cfg = Config.load()
    assert (cfg.profile, cfg.bucket, cfg.runtime_arn, cfg.idle_timeout) == ("work", "bkt", "arn:x:runtime/rt-9", 900)


def test_onboard_uses_the_local_git_identity_and_an_explicit_name(onboarding, monkeypatch):
    monkeypatch.setattr(p, "_git_config", lambda key: {"user.name": "Jane D", "user.email": "j@example.com"}[key])
    p.cmd_onboard(None, None, "ns", "Team Bot", 1024, 600, False)
    params = onboarding["deploys"][0][1]
    assert params["DeveloperName"] == "team-bot" and params["GitUserName"] == "Jane D"
    assert params["GitUserEmail"] == "j@example.com"


def test_onboard_runs_the_health_check_and_sets_retention_again(onboarding, monkeypatch):
    from nightshift import doctor

    ran = []
    monkeypatch.setattr(doctor, "run_doctor", lambda quick: ran.append(quick))
    p.cmd_onboard(None, None, "ns", None, 1024, 600, True)
    assert ran == [False] and onboarding["retention"] == 2


def test_onboard_needs_a_region(onboarding):
    onboarding["session"].region_name = None
    with pytest.raises(NsError, match="No AWS Region"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)


def test_onboard_needs_a_published_image_and_stores_nothing_without_one(onboarding):
    onboarding["ssm"].get_parameter.side_effect = onboarding["ssm"].exceptions.ParameterNotFound()
    with pytest.raises(NsError, match="ns admin build-image"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    assert onboarding["stored"] == [] and onboarding["deploys"] == []


def test_onboard_without_a_base_stack_stops_before_asking_for_keys(onboarding, monkeypatch):
    def no_base(*a):
        raise NsError("Stack ns-base doesn't exist in ca-central-1.")

    monkeypatch.setattr(p, "stack_outputs", no_base)
    with pytest.raises(NsError, match="ns-base"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    assert onboarding["stored"] == []


def test_onboard_refuses_a_name_that_belongs_to_someone_else(onboarding):
    onboarding["session"].client.side_effect = None
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "other-person"})
    clients = {"sts": sts_as("jane-doe"), "ssm": onboarding["ssm"], "cloudformation": cf}
    clients["sts"].get_caller_identity.return_value["Account"] = "1"
    onboarding["session"].client.side_effect = lambda name, **kw: clients[name]
    with pytest.raises(NsError, match="belongs to another person"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    assert onboarding["stored"] == []
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, takeover=True)
    assert len(onboarding["deploys"]) == 1


# ------------------------------------------------------------------ upgrade


def upgrade_setup(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config(profile="work").save()
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-4"}}
    seen = {}
    monkeypatch.setattr(p, "make_session", lambda profile, region: seen.update(args=(profile, region)) or
                        session_with(ssm=ssm, ecr=MagicMock()))
    monkeypatch.setattr(p, "_deploy_developer", lambda session, names, changes: seen.update(changes=changes, names=names))
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"ImageUri": "img:build-3"})
    return seen, ssm


def test_upgrade_moves_the_runtime_to_the_latest_image_and_keeps_other_settings(monkeypatch, tmp_path):
    seen, ssm = upgrade_setup(monkeypatch, tmp_path)
    assert p.cmd_upgrade(None, None) == 0
    assert seen["changes"] == {"ImageUri": "img:build-4"} and seen["args"] == ("work", "ca-central-1")
    ssm.get_parameter.assert_called_once_with(Name="/ns/agent-image-uri")
    assert seen["names"] == NAMES


def test_upgrade_can_change_aws_access_and_prefers_command_line_profile(monkeypatch, tmp_path):
    seen, _ = upgrade_setup(monkeypatch, tmp_path)
    p.cmd_upgrade("other", "us-east-1", "view")
    assert seen["changes"] == {"ImageUri": "img:build-4", "AwsAccess": "view"}
    assert seen["args"] == ("other", "us-east-1")


def test_upgrade_needs_a_configured_machine(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "none"))
    with pytest.raises(NsError, match="ns onboard"):
        p.cmd_upgrade(None, None)


def test_upgrade_passes_the_new_image_and_current_parameters_to_the_stack(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-5"}}
    cf = FakeCloudFormation("CREATE_COMPLETE", parameters=["Prefix", "ImageUri", "AwsAccess"],
                            tags={p.IDENTITY_TAG: "jane-doe"})
    session = session_with(ssm=ssm, cloudformation=cf, sts=sts_as("jane-doe"))
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: True)
    assert p.cmd_upgrade(None, None) == 0
    params = {x["ParameterKey"]: x for x in call(cf, "update_stack")["Parameters"]}
    assert params["ImageUri"]["ParameterValue"] == "img:build-5"
    assert params["Prefix"] == {"ParameterKey": "Prefix", "UsePreviousValue": True}
    assert "MemoryMiB" not in params  # a parameter the stack never had keeps the template default


def test_upgrade_no_wait_starts_the_update_and_says_how_to_check(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-5"}}
    cf = FakeCloudFormation("CREATE_COMPLETE", parameters=["ImageUri"], tags={p.IDENTITY_TAG: "jane-doe"})
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(ssm=ssm, cloudformation=cf, sts=sts_as("jane-doe")))
    monkeypatch.setattr(p, "_wait", lambda *a: pytest.fail("must not wait"))
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: pytest.fail("no outputs yet"))
    assert p.cmd_upgrade(None, None, wait=False) == 0
    assert call(cf, "update_stack")["Parameters"][0]["ParameterValue"] == "img:build-5"
    err = capsys.readouterr().err
    assert "ns-dev-jane-doe" in err and "img:build-5" in err and "ns doctor" in err
    assert "aws cloudformation describe-stacks --stack-name ns-dev-jane-doe" in err


def test_upgrade_waits_by_default(monkeypatch, tmp_path):
    seen, _ = upgrade_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(p, "_deploy_developer", lambda s, n, c, wait=True: seen.update(wait=wait))
    p.cmd_upgrade(None, None)
    assert seen["wait"] is True


def test_no_wait_flag_reaches_cmd_upgrade(monkeypatch):
    from nightshift import cli

    got = {}
    monkeypatch.setattr(p, "cmd_upgrade", lambda *a: got.update(args=a) or 0)
    assert cli.main(["upgrade", "--no-wait"]) == 0
    assert got["args"][6] is False
    cli.main(["upgrade"])
    assert got["args"][6] is True


def test_interrupting_the_wait_says_the_update_keeps_running(monkeypatch, capsys):
    cf = FakeCloudFormation("CREATE_COMPLETE")

    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(p, "_wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        p.deploy_stack(session_with(cloudformation=cf), "ns-dev-x", "{}", {}, {})
    err = capsys.readouterr().err
    assert "keeps running in CloudFormation" in err and "describe-stacks --stack-name ns-dev-x" in err


# ------------------------------------------------------------------ offboard


def test_delete_prefix_deletes_versions_and_markers_in_batches_of_1000():
    s3 = MagicMock()
    versions = [{"Key": f"k{i}", "VersionId": "1"} for i in range(1500)]
    s3.get_paginator.return_value.paginate.return_value = [
        {"Versions": versions, "DeleteMarkers": [{"Key": "m", "VersionId": "2"}]}, {}]
    s3.delete_objects.side_effect = [{}, {"Errors": [{"Key": "m", "Code": "Denied"}]}]
    deleted, errors = p._delete_prefix(s3, "bkt", "agents/users/jane/")
    assert (deleted, errors) == (1500, ["m: Denied"])
    assert [len(c.kwargs["Delete"]["Objects"]) for c in s3.delete_objects.call_args_list] == [1000, 501]


def logs_mock():
    logs = MagicMock()
    logs.exceptions.ResourceNotFoundException = type("NotFound", (Exception,), {})
    logs.exceptions.ClientError = ClientError
    return logs


def offboard_setup(monkeypatch, tmp_path, cf):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    control = control_client()
    control.list_tags_for_resource.return_value = {"tags": {p.IDENTITY_TAG: "jane-doe"}}  # my key providers
    s3 = MagicMock()
    logs = logs_mock()
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(
        cloudformation=cf, s3=s3, logs=logs, sts=sts_as("jane-doe"), **{"bedrock-agentcore-control": control}))
    return control, s3, logs


def test_offboard_asks_for_confirmation_and_deletes_nothing_otherwise(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    control, _, _ = offboard_setup(monkeypatch, tmp_path, cf)
    monkeypatch.setattr("builtins.input", lambda prompt: "wrong")
    with pytest.raises(NsError, match="Not confirmed"):
        p.cmd_offboard(None, None, False, False)
    assert cf.calls == [] and (tmp_path / "config.json").exists()
    control.delete_api_key_credential_provider.assert_not_called()


def test_offboard_deletes_the_stack_keys_and_files_then_the_local_settings(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    control, s3, _ = offboard_setup(monkeypatch, tmp_path, cf)
    s3.get_paginator.return_value.paginate.return_value = [{"Versions": [{"Key": "a", "VersionId": "1"}]}]
    s3.delete_objects.return_value = {}
    monkeypatch.setattr("builtins.input", lambda prompt: "jane-doe")
    assert p.cmd_offboard(None, None, True, False) == 0
    assert [name for name, _ in cf.calls] == ["delete_stack", "wait"]
    providers = [c.kwargs["name"] for c in control.delete_api_key_credential_provider.call_args_list]
    assert providers == ["ns-jane-doe-kiro", "ns-jane-doe-github"]
    prefixes = [c.kwargs["Prefix"] for c in s3.get_paginator.return_value.paginate.call_args_list]
    assert prefixes == ["agents/users/jane-doe/", "exchange/jane-doe/"]
    assert not (tmp_path / "config.json").exists()


def test_offboard_ignores_things_that_are_already_gone(monkeypatch, tmp_path):
    control, s3, _ = offboard_setup(monkeypatch, tmp_path, FakeCloudFormation(None))
    gone = control.exceptions.ResourceNotFoundException
    control.delete_api_key_credential_provider.side_effect = gone()
    control.delete_workload_identity.side_effect = gone()
    assert p.cmd_offboard(None, None, False, True) == 0
    s3.get_paginator.assert_not_called()  # files are kept unless asked for


def test_offboard_reports_a_stack_that_cannot_be_deleted_and_keeps_the_settings(monkeypatch, tmp_path, capsys):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.get_waiter = lambda name: types.SimpleNamespace(wait=MagicMock(side_effect=RuntimeError("DELETE_FAILED")))
    offboard_setup(monkeypatch, tmp_path, cf)
    assert p.cmd_offboard(None, None, False, True) == 1
    assert (tmp_path / "config.json").exists()
    assert "FAILED stack ns-dev-jane-doe: DELETE_FAILED" in capsys.readouterr().err
def test_cost_guardrails_are_off_by_default_and_need_budget_and_email():
    text = (TEMPLATES / "developer.yaml").read_text()
    params = text.split("Conditions:")[0]
    assert "MonthlyBudgetUsd:" in params and "BudgetAlertEmail:" in params
    assert params.split("MonthlyBudgetUsd:")[1].split("Description")[0].count("Default: 0") == 1
    assert params.split("BudgetAlertEmail:")[1].split("Description")[0].count('Default: ""') == 1
    conditions = text.split("Conditions:")[1].split("Resources:")[0]
    assert "CostGuardrails: !And" in conditions
    # Every guardrail resource is conditional, so existing stacks get nothing new.
    for resource in ("CostBudget", "CostAlertTopic", "RuntimeActivityAlarm"):
        block = text.split(f"  {resource}:\n")[1].split("\n\n")[0]
        assert "Condition: CostGuardrails" in block, resource
    assert "AWS::Budgets::Budget" in text and "ComparisonOperator: GreaterThanOrEqualToThreshold" in text
    assert "MemoryUsed-GBHours" in text and "AWS/Bedrock-AgentCore" in text


def test_cost_guardrail_params():
    from nightshift.provisioning import cost_guardrail_params

    assert cost_guardrail_params(None, None) == {}  # keep the stack's values
    assert cost_guardrail_params(50, "a@example.com") == {"MonthlyBudgetUsd": "50", "BudgetAlertEmail": "a@example.com"}
    assert cost_guardrail_params(12.5, "a@example.com")["MonthlyBudgetUsd"] == "12.5"
    assert cost_guardrail_params(1_000_000, "a@example.com")["MonthlyBudgetUsd"] == "1000000"
    # One of the two alone is fine when the stack already has the other.
    current = {"MonthlyBudgetUsd": "20", "BudgetAlertEmail": "old@example.com"}
    assert cost_guardrail_params(None, "new@example.com", current) == {"MonthlyBudgetUsd": "20",
                                                                        "BudgetAlertEmail": "new@example.com"}
    assert cost_guardrail_params(30, None, current)["BudgetAlertEmail"] == "old@example.com"
    # 0 switches off and clears the address.
    assert cost_guardrail_params(0, None, current) == {"MonthlyBudgetUsd": "0", "BudgetAlertEmail": ""}


def test_switching_guardrails_on_fits_the_alarms_to_memory():
    from nightshift.provisioning import alarm_thresholds, cost_guardrail_params

    assert alarm_thresholds(8192) == {"ActivityAlarmHourlyGbHours": "12", "ActivityAlarmGbHours": "128"}
    assert alarm_thresholds("4096") == {"ActivityAlarmHourlyGbHours": "6", "ActivityAlarmGbHours": "64"}
    assert alarm_thresholds(512) == {"ActivityAlarmHourlyGbHours": "1", "ActivityAlarmGbHours": "8"}
    # Off -> on on an existing stack replaces leftover thresholds (the old 32 and 192).
    old = {"MonthlyBudgetUsd": "0", "BudgetAlertEmail": "", "MemoryMiB": "4096",
           "ActivityAlarmHourlyGbHours": "32", "ActivityAlarmGbHours": "192"}
    assert cost_guardrail_params(50, "a@example.com", old) == {
        "MonthlyBudgetUsd": "50", "BudgetAlertEmail": "a@example.com",
        "ActivityAlarmHourlyGbHours": "6", "ActivityAlarmGbHours": "64"}
    # Already on: the stack's own (maybe tuned) thresholds are kept.
    on = dict(old, MonthlyBudgetUsd="20", BudgetAlertEmail="a@example.com")
    assert cost_guardrail_params(30, None, on) == {"MonthlyBudgetUsd": "30", "BudgetAlertEmail": "a@example.com"}
    # Switching off never touches them.
    assert "ActivityAlarmGbHours" not in cost_guardrail_params(0, None, on)


@pytest.mark.parametrize("budget,email", [(50, None), (None, "a@example.com"), (0, "a@example.com"),
                                          (-1, "a@example.com"), (2_000_000, "a@example.com"), (50, "not-an-email")])
def test_cost_guardrail_params_reject_incomplete_or_bad_input(budget, email):
    from nightshift.config import NsError
    from nightshift.provisioning import cost_guardrail_params

    with pytest.raises(NsError):
        cost_guardrail_params(budget, email)


def test_onboard_and_upgrade_accept_cost_guardrail_flags():
    from nightshift.cli import _parser

    parser = _parser()
    args = parser.parse_args(["onboard"])
    assert args.monthly_budget is None and args.budget_email is None
    args = parser.parse_args(["onboard", "--monthly-budget", "75", "--budget-email", "a@example.com"])
    assert args.monthly_budget == 75 and args.budget_email == "a@example.com"
    assert parser.parse_args(["upgrade"]).monthly_budget is None  # keep the stack's current setting
    assert parser.parse_args(["upgrade", "--monthly-budget", "0"]).monthly_budget == 0
    with pytest.raises(SystemExit):
        parser.parse_args(["upgrade", "--monthly-budget", "lots"])


def test_upgrade_passes_guardrail_values_to_the_stack(monkeypatch):
    from nightshift import provisioning as p

    seen = {}
    monkeypatch.setattr(p.Config, "load", lambda: p.Config(profile=None, region="ca-central-1", prefix="ns",
                                                            developer="bob", github_user="bob", bucket="b",
                                                            runtime_arn="arn", stack="ns-dev-bob"))
    monkeypatch.setattr(p, "make_session", lambda *a: type("S", (), {"client": lambda self, n: type(
        "C", (), {"get_parameter": lambda self, Name: {"Parameter": {"Value": "img"}}})()})())
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {})
    monkeypatch.setattr(p, "_deploy_developer", lambda session, names, changes: seen.update(changes))
    assert p.cmd_upgrade(None, None, None, 40, "a@example.com") == 0
    assert seen == {"ImageUri": "img", "MonthlyBudgetUsd": "40", "BudgetAlertEmail": "a@example.com"}
def test_image_build_also_tags_the_git_commit_and_keeps_the_existing_tags():
    text = (TEMPLATES / "base.yaml").read_text()
    assert "docker push $IMAGE_REPO:build-$CODEBUILD_BUILD_NUMBER" in text
    assert "docker push $IMAGE_REPO:latest" in text
    assert "docker tag $IMAGE_REPO:latest $IMAGE_REPO:$GIT_IMAGE_TAG" in text
    assert "docker push $IMAGE_REPO:$GIT_IMAGE_TAG" in text


def _git_repo(path, dirty=False):
    import subprocess

    def run(*args):
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)

    run("init", "-q")
    (path / "Dockerfile").write_text("FROM scratch\n")
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x")
    if dirty:
        (path / "Dockerfile").write_text("FROM scratch\n# changed\n")
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def test_git_image_tag_is_the_short_commit_sha(tmp_path):
    from nightshift.provisioning import git_image_tag

    sha = _git_repo(tmp_path)
    assert git_image_tag(tmp_path) == f"git-{sha[:12]}"


def test_git_image_tag_marks_uncommitted_changes(tmp_path):
    from nightshift.provisioning import git_image_tag

    sha = _git_repo(tmp_path, dirty=True)
    assert git_image_tag(tmp_path) == f"git-{sha[:12]}-dirty"


def test_git_image_tag_is_none_outside_a_repository(tmp_path):
    from nightshift.provisioning import git_image_tag

    assert git_image_tag(tmp_path) is None


class _FakeEcr:
    def __init__(self, tags=None, error=None):
        self.tags, self.error, self.calls = tags, error, []

    def describe_images(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"imageDetails": [{"imageTags": self.tags}]}


class _FakeSession:
    def __init__(self, ecr):
        self.ecr = ecr

    def client(self, name):
        assert name == "ecr"
        return self.ecr


def test_describe_image_shows_the_git_tag_of_a_build():
    from nightshift.provisioning import describe_image

    ecr = _FakeEcr(["latest", "build-7", "git-1a2b3c4d5e6f"])
    uri = "123456789012.dkr.ecr.ca-central-1.amazonaws.com/ns-agent:build-7"
    assert describe_image(_FakeSession(ecr), uri) == "build-7 (git-1a2b3c4d5e6f)"
    assert ecr.calls == [{"repositoryName": "ns-agent", "imageIds": [{"imageTag": "build-7"}]}]


def test_describe_image_falls_back_to_the_build_tag():
    from nightshift.provisioning import describe_image

    uri = "123456789012.dkr.ecr.ca-central-1.amazonaws.com/ns-agent:build-7"
    assert describe_image(_FakeSession(_FakeEcr(["build-7"])), uri) == "build-7"  # built before git tags
    assert describe_image(_FakeSession(_FakeEcr(error=RuntimeError("AccessDenied"))), uri) == "build-7"


def test_upgrade_can_pin_an_older_image():
    from nightshift.provisioning import pinned_image_uri

    latest = "123456789012.dkr.ecr.ca-central-1.amazonaws.com/ns-agent:build-9"
    assert pinned_image_uri(latest, "build-7").endswith("/ns-agent:build-7")
    assert pinned_image_uri(latest, "git-1a2b3c4d5e6f").endswith("/ns-agent:git-1a2b3c4d5e6f")
    for bad in ("../x", "build-", "other-repo:build-1", "git-xyz"):
        with pytest.raises(NsError):
            pinned_image_uri(latest, bad)


def test_upgrade_accepts_an_image_option():
    from nightshift.cli import _parser

    parser = _parser()
    assert parser.parse_args(["upgrade"]).image is None
    assert parser.parse_args(["upgrade", "--image", "build-7"]).image == "build-7"


# ------------------------------------------------------------------ bug-hunt regressions


@pytest.mark.parametrize("raw, expected", [("a", "dev-a"), ("7", "dev-7"), ("ab", "ab")])
def test_short_names_still_satisfy_the_template_pattern(raw, expected):
    assert p.sanitize_name(raw) == expected


def test_reonboarding_keeps_the_cost_guardrails_of_the_existing_stack(onboarding):
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, yes=True)
    params = onboarding["deploys"][0][1]
    assert params["MonthlyBudgetUsd"] is None and params["BudgetAlertEmail"] is None
    assert params["ActivityAlarmGbHours"] is None


def test_reonboarding_can_still_set_the_cost_guardrails(onboarding):
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, monthly_budget=50, budget_email="a@b.ca")
    params = onboarding["deploys"][0][1]
    assert (params["MonthlyBudgetUsd"], params["BudgetAlertEmail"]) == ("50", "a@b.ca")


def test_a_nan_budget_is_rejected():
    with pytest.raises(NsError, match="between 0 and 1000000"):
        p.cost_guardrail_params(float("nan"), "a@b.ca")


# ------------------------------------------------------------------ admin profile


def _seen_session_args(monkeypatch):
    seen = {}
    monkeypatch.setattr(p, "make_session", lambda profile, region: seen.update(args=(profile, region)) or MagicMock())
    return seen


def test_admin_session_uses_the_saved_profile(monkeypatch):
    seen = _seen_session_args(monkeypatch)
    monkeypatch.setattr(p.Config, "load", classmethod(lambda cls: MagicMock(profile="dev", region="ca-central-1")))
    p._admin_session(None, None)
    assert seen["args"] == ("dev", "ca-central-1")
    p._admin_session("other", "us-east-1")
    assert seen["args"] == ("other", "us-east-1")


def test_admin_session_works_without_a_saved_config(monkeypatch):
    seen = _seen_session_args(monkeypatch)

    def missing(cls):
        raise p.NsError("not set up")

    monkeypatch.setattr(p.Config, "load", classmethod(missing))
    p._admin_session(None, None)
    assert seen["args"] == (None, None)


def test_expired_login_prints_the_profile_instead_of_a_traceback(monkeypatch, capsys):
    import botocore.exceptions as be

    from nightshift import cli

    def boom(args):
        raise be.LoginRefreshRequired()

    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(cli, "_dispatch", boom)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: MagicMock(profile="dev")))
    assert cli.main(["admin", "build-image"]) == 2
    err = capsys.readouterr().err
    assert "profile 'dev'" in err and "aws sso login --profile dev" in err


# ------------------------------------------------------------------ audit fixes: image publishing


def test_codebuild_records_the_image_after_every_push_and_never_moves_it_back():
    text = (TEMPLATES / "base.yaml").read_text()
    build_spec = text.split("BuildSpec: |")[1].split("Artifacts:")[0]
    put = build_spec.index("aws ssm put-parameter")
    for push in ("docker push $IMAGE_REPO:build-", "docker push $IMAGE_REPO:latest", "docker push $IMAGE_REPO:$GIT_IMAGE_TAG"):
        assert build_spec.index(push) < put, push
    assert '$IMAGE_REPO:build-$CODEBUILD_BUILD_NUMBER"' in build_spec[put:]
    assert '"$number" -lt "$CODEBUILD_BUILD_NUMBER"' in build_spec  # an older build never overwrites a newer one
    assert "Name: IMAGE_PARAMETER" in text and '"/${Prefix}/agent-image-uri"' in text


def test_image_build_role_can_write_only_the_image_parameter():
    text = (TEMPLATES / "base.yaml").read_text()
    assert text.count("ssm:PutParameter") == 1
    statement = text.split("Sid: PublishImagePointer")[1].split("ImageBuild:")[0]
    assert "ssm:PutParameter" in statement
    assert 'parameter/${Prefix}/agent-image-uri"' in statement and 'Resource: "*"' not in statement


def _publish_session(current):
    ssm = MagicMock()
    ssm.exceptions.ParameterNotFound = type("ParameterNotFound", (Exception,), {})
    if current is None:
        ssm.get_parameter.side_effect = ssm.exceptions.ParameterNotFound()
    else:
        ssm.get_parameter.return_value = {"Parameter": {"Value": current}}
    return session_with(ssm=ssm), ssm


def test_the_cli_fallback_does_not_move_the_image_back_to_an_older_build():
    session, ssm = _publish_session("r/ns-agent:build-19")
    p._record_published_image(session, "ns", "r/ns-agent:build-18")
    ssm.put_parameter.assert_not_called()


def test_the_cli_fallback_writes_a_newer_or_missing_value_and_skips_an_equal_one():
    for current, expect_write in ((None, True), ("r/ns-agent:build-17", True), ("r/ns-agent:build-18", False)):
        session, ssm = _publish_session(current)
        p._record_published_image(session, "ns", "r/ns-agent:build-18")
        assert ssm.put_parameter.called is expect_write, current


def test_an_interrupted_build_prints_the_build_id_and_says_it_continues(image_source, monkeypatch, capsys):
    session = build_session([])
    session.client("codebuild").batch_get_builds.side_effect = KeyboardInterrupt
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(KeyboardInterrupt):
        p.admin_build_image(None, None, "ns", str(image_source))
    err = capsys.readouterr().err
    assert "b1" in err and "keeps running" in err
    session.client("ssm").put_parameter.assert_not_called()


def test_each_build_uploads_its_own_zip_and_starts_from_it(image_source, monkeypatch):
    keys = []
    for _ in range(2):
        session = build_session([{"currentPhase": "COMPLETED", "buildStatus": "SUCCEEDED", "buildNumber": 7}])
        monkeypatch.setattr(p, "make_session", lambda *a, session=session: session)
        p.admin_build_image(None, None, "ns", str(image_source))
        bucket, key = session.client("s3").upload_file.call_args.args[1:3]
        start = session.client("codebuild").start_build.call_args.kwargs
        assert key.startswith("build/") and key != "build/agent-image.zip"
        assert start["sourceLocationOverride"] == f"{bucket}/{key}"
        keys.append(key)
    assert keys[0] != keys[1]


def test_the_local_zip_is_deleted_when_the_upload_fails(image_source, monkeypatch):
    session = build_session([])
    session.client("s3").upload_file.side_effect = RuntimeError("no network")
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(RuntimeError):
        p.admin_build_image(None, None, "ns", str(image_source))
    assert not list(Path(p.config_dir()).glob("agent-image*.zip"))
    session.client("codebuild").start_build.assert_not_called()


def test_image_zip_is_an_allow_list_without_dotfiles_or_stray_folders(tmp_path):
    import zipfile

    src = tmp_path / "src"
    for name in ("Dockerfile", "run.sh", "ns-remote", "healthcheck.py", "git-credential-tokenvault", "pip-constraints.txt",
                 "guard/a.sh", "steering/a.md", "steering/.hidden.md", "guard/.secret",
                 ".env", ".git/config", "node_modules/x/index.js", "notes.txt", "steering/project.md"):
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text("x")
    target = tmp_path / "out.zip"
    p._zip_image_source(src, target)
    assert sorted(zipfile.ZipFile(target).namelist()) == [
        "Dockerfile", "git-credential-tokenvault", "guard/a.sh", "healthcheck.py", "ns-remote", "pip-constraints.txt",
        "run.sh",
        "steering/a.md"]
    assert "ns-lock" in p._IMAGE_INCLUDE


def test_dockerignore_allows_what_the_zip_allows():
    dockerignore = (Path(p.__file__).parents[3] / "kiro" / ".dockerignore").read_text().splitlines()
    assert "*" in dockerignore
    allowed = {line[1:] for line in dockerignore if line.startswith("!")}
    assert allowed == p._IMAGE_INCLUDE
    assert "**/.*" in dockerignore and "steering/project.md" in dockerignore


def test_steering_files_are_hashed_into_the_git_tag_and_listed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    monkeypatch.setattr(p, "stack_outputs", lambda *a: {"BucketName": "bkt", "ImageBuildProject": "proj",
                                                         "ImageRepositoryUri": "1.dkr.ecr/ns"})
    src = tmp_path / "kiro"
    src.mkdir()
    _git_repo(src)
    (src / "steering").mkdir()
    (src / "steering" / "agent.md").write_text("own")  # untracked: the tree is dirty
    team = tmp_path / "team"
    team.mkdir()
    (team / "a.md").write_text("one")  # outside the repository, like a team's own bundle

    def build() -> str:
        session = build_session([{"currentPhase": "COMPLETED", "buildStatus": "SUCCEEDED", "buildNumber": 7}])
        monkeypatch.setattr(p, "make_session", lambda *a: session)
        p.admin_build_image(None, None, "ns", str(src), allow_dirty=True, team_steering=str(team))
        return session.client("codebuild").start_build.call_args.kwargs["environmentVariablesOverride"][0]["value"]

    first = build()
    assert re.fullmatch(r"git-[0-9a-f]{12}-s[0-9a-f]{8}-dirty", first)  # the steering folder is untracked: dirty
    assert "team-steering/a.md" in capsys.readouterr().err
    (team / "a.md").write_text("two")
    assert build().split("-s")[1] != first.split("-s")[1]


def test_steering_digest_depends_on_names_and_contents():
    assert p.steering_digest({"a.md": "1"}) != p.steering_digest({"a.md": "2"})
    assert p.steering_digest({"a.md": "1"}) != p.steering_digest({"b.md": "1"})
    assert p.steering_digest({"a.md": "1", "b.md": "2"}) == p.steering_digest({"b.md": "2", "a.md": "1"})


def test_pinned_image_uri_takes_the_steering_hash_and_refuses_latest():
    latest = "1.dkr.ecr.ca-central-1.amazonaws.com/ns-agent:build-9"
    assert p.pinned_image_uri(latest, "git-1a2b3c4d5e6f-s0a1b2c3d").endswith(":git-1a2b3c4d5e6f-s0a1b2c3d")
    assert p.pinned_image_uri(latest, "git-1a2b3c4d5e6f-s0a1b2c3d-dirty").endswith("-dirty")
    with pytest.raises(NsError, match="never updated"):
        p.pinned_image_uri(latest, "latest")


# ------------------------------------------------------------------ audit fixes: build numbers


@pytest.mark.parametrize("uri, number", [("r/ns:build-7", 7), ("r/ns:build-12", 12), ("r/ns:latest", None),
                                         ("r/ns:git-1a2b3c4d5e6f", None), ("r/ns:build-x", None), (None, None)])
def test_build_number_comes_from_the_tag_not_the_string(uri, number):
    assert p.build_number(uri) == number


def test_build_10_is_newer_than_build_9():
    assert p.build_number("r/ns:build-10") > p.build_number("r/ns:build-9")  # a string compare says the opposite


def test_upgrade_refuses_to_move_to_a_lower_build(monkeypatch, tmp_path):
    seen, _ = upgrade_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"ImageUri": "img:build-19"})
    with pytest.raises(NsError, match="build-19.*newer than the published build-4.*--image build-4"):
        p.cmd_upgrade(None, None)
    assert "changes" not in seen


def test_upgrade_moves_to_a_lower_build_when_asked_with_image(monkeypatch, tmp_path):
    seen, ssm = upgrade_setup(monkeypatch, tmp_path)
    ssm.get_parameter.return_value = {"Parameter": {"Value": "1.dkr.ecr/ns-agent:build-9"}}
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"ImageUri": "1.dkr.ecr/ns-agent:build-19"})
    assert p.cmd_upgrade(None, None, image_tag="build-4") == 0
    assert seen["changes"] == {"ImageUri": "1.dkr.ecr/ns-agent:build-4"}


def test_upgrade_moves_a_pinned_runtime_to_the_published_build(monkeypatch, tmp_path):
    seen, _ = upgrade_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"ImageUri": "img:git-1a2b3c4d5e6f"})
    assert p.cmd_upgrade(None, None) == 0
    assert seen["changes"] == {"ImageUri": "img:build-4"}


# ------------------------------------------------------------------ audit fixes: changed or not


def _up_to_date_cf():
    cf = FakeCloudFormation("CREATE_COMPLETE", parameters=["ImageUri"], tags={p.IDENTITY_TAG: "jane-doe"})
    cf.update_stack = lambda **kw: (_ for _ in ()).throw(
        ClientError({"Error": {"Code": "ValidationError", "Message": "No updates are to be performed."}}, "UpdateStack"))
    return cf


def test_deploy_stack_reports_whether_it_changed_anything():
    cf = FakeCloudFormation("CREATE_COMPLETE")
    assert p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {}, {}).changed is True
    assert p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {}, {}, wait=False).changed is True
    assert p.deploy_stack(session_with(cloudformation=_up_to_date_cf()), "s", "{}", {}, {}).changed is False


def _upgrade_with_no_updates(monkeypatch, tmp_path, **kwargs):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    saved_config().save()
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-5"}}
    session = session_with(ssm=ssm, cloudformation=_up_to_date_cf(), sts=sts_as("jane-doe"))
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"ImageUri": "img:build-5"})
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: True)
    return p.cmd_upgrade(None, None, **kwargs)


def test_upgrade_no_wait_says_already_up_to_date_instead_of_update_started(monkeypatch, tmp_path, capsys):
    assert _upgrade_with_no_updates(monkeypatch, tmp_path, wait=False) == 0
    err = capsys.readouterr().err
    assert "Already up to date" in err and "Update started" not in err


def test_upgrade_that_waits_says_nothing_changed(monkeypatch, tmp_path, capsys):
    assert _upgrade_with_no_updates(monkeypatch, tmp_path) == 0
    err = capsys.readouterr().err
    assert "Nothing to change" in err and "Done. New sessions" not in err


# ------------------------------------------------------------------ audit fixes: offboard and names


def test_offboard_deletes_the_runtime_log_group_after_the_stack(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    _, _, logs = offboard_setup(monkeypatch, tmp_path, cf)
    assert p.cmd_offboard(None, None, False, True) == 0
    logs.delete_log_group.assert_called_once_with(
        logGroupName=p.runtime_log_group(saved_config().runtime_arn))
    assert next(name for name, _ in cf.calls) == "delete_stack"


def test_offboard_is_fine_when_the_log_group_is_already_gone(monkeypatch, tmp_path):
    _, _, logs = offboard_setup(monkeypatch, tmp_path, FakeCloudFormation(None))
    logs.delete_log_group.side_effect = logs.exceptions.ResourceNotFoundException()
    assert p.cmd_offboard(None, None, False, True) == 0


def test_offboard_reports_a_log_group_it_cannot_delete(monkeypatch, tmp_path, capsys):
    _, _, logs = offboard_setup(monkeypatch, tmp_path, FakeCloudFormation(None))
    logs.delete_log_group.side_effect = RuntimeError("boom")
    assert p.cmd_offboard(None, None, False, True) == 1
    assert "FAILED runtime log group: boom" in capsys.readouterr().err


def test_offboard_tells_a_developer_without_log_permission_how_to_finish(monkeypatch, tmp_path, capsys):
    _, _, logs = offboard_setup(monkeypatch, tmp_path, FakeCloudFormation(None))
    logs.delete_log_group.side_effect = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "x")
    assert p.cmd_offboard(None, None, False, True) == 0
    assert "aws logs delete-log-group --log-group-name /aws/bedrock-agentcore/runtimes/" in capsys.readouterr().err


def test_the_name_base_is_reserved():
    for raw in ("base", "Base", "BASE"):
        with pytest.raises(NsError, match="reserved"):
            p.sanitize_name(raw)
    assert p.sanitize_name("base-2") == "base-2"
    assert p.Names("ns", "base").stack == p.base_stack("ns-dev")  # the clash the reservation prevents
    assert "(?!base$)" in (TEMPLATES / "developer.yaml").read_text()


# ------------------------------------------------------------------ audit fixes: templates


def test_trust_policies_name_the_source_arn_where_it_is_known():
    base = (TEMPLATES / "base.yaml").read_text()
    developer = (TEMPLATES / "developer.yaml").read_text()
    for service in ("vpc-flow-logs", "elasticfilesystem", "codebuild"):
        block = base.split(f"Service: {service}.amazonaws.com")[1].split("Policies:")[0]
        assert "aws:SourceAccount" in block and "ArnLike" in block and "aws:SourceArn" in block, service
    block = developer.split("Service: bedrock-agentcore.amazonaws.com")[1].split("ManagedPolicyArns")[0]
    assert "ArnLike" in block and ":bedrock-agentcore:${AWS::Region}:${AWS::AccountId}:runtime/${RuntimeName}-*" in block
    assert "project/${Prefix}-agent-image" in base and "file-system/*" in base and "vpc-flow-log/*" in base


def test_s3_files_role_events_are_limited_to_this_region_and_account():
    text = (TEMPLATES / "base.yaml").read_text()
    assert "arn:${AWS::Partition}:events:*" not in text
    assert text.count("arn:${AWS::Partition}:events:${AWS::Region}:${AWS::AccountId}:rule/") == 2


def test_runtime_role_lists_exact_s3_actions_and_denies_version_deletion():
    text = (TEMPLATES / "developer.yaml").read_text()
    block = text.split("Sid: OwnObjects")[1].split("Sid: ListOwnPrefixes")[0]
    assert "s3:GetObject*" not in text and "s3:PutObject*" not in text and "s3:DeleteObject*" not in text
    for action in ("s3:GetObject\n", "s3:PutObject\n", "s3:DeleteObject\n"):
        assert action in block
    deny = block.split("Sid: NoVersionDeletion")[1]
    assert "Effect: Deny" in deny and "Action: s3:DeleteObjectVersion" in deny
    assert "s3:DeleteObjectVersion" not in block.split("Sid: NoVersionDeletion")[0]


def test_runtime_role_logs_are_limited_to_this_developers_runtime_log_groups():
    text = (TEMPLATES / "developer.yaml").read_text()
    assert "log-group:/aws/bedrock-agentcore/*" not in text
    logs = text.split("- Sid: Logs\n")[1].split("- Sid: LogsDescribe")[0]
    assert "log-group:/aws/bedrock-agentcore/runtimes/${RuntimeName}-*" in logs
    assert "logs:DescribeLogGroups" not in logs
    assert "random suffix" in text  # the remaining wildcard is explained


def test_image_tags_are_immutable_except_latest_and_dirty_builds():
    text = (TEMPLATES / "base.yaml").read_text()
    assert "ImageTagMutability: IMMUTABLE_WITH_EXCLUSION" in text
    filters = text.split("ImageTagMutabilityExclusionFilters:")[1].split("ImageScanningConfiguration")[0]
    assert "ImageTagMutabilityExclusionFilterValue: latest" in filters and '"git-*-dirty"' in filters
    assert "build-" not in filters


# ------------------------------------------------------------------ audit fixes


def test_offboard_keeps_the_files_when_the_stack_could_not_be_deleted(monkeypatch, tmp_path, capsys):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.get_waiter = lambda name: types.SimpleNamespace(wait=MagicMock(side_effect=RuntimeError("DELETE_FAILED")))
    _, s3, _ = offboard_setup(monkeypatch, tmp_path, cf)
    assert p.cmd_offboard(None, None, True, True) == 1
    s3.get_paginator.assert_not_called()
    s3.delete_objects.assert_not_called()
    assert "Kept the files" in capsys.readouterr().err
    assert (tmp_path / "config.json").exists()


def test_offboard_can_force_the_file_purge_after_a_failed_stack_delete(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE")
    cf.get_waiter = lambda name: types.SimpleNamespace(wait=MagicMock(side_effect=RuntimeError("DELETE_FAILED")))
    _, s3, _ = offboard_setup(monkeypatch, tmp_path, cf)
    s3.get_paginator.return_value.paginate.return_value = []
    assert p.cmd_offboard(None, None, True, True, force_files=True) == 1
    assert s3.get_paginator.call_count == 2


def test_offboard_refuses_a_stack_that_belongs_to_someone_else(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "other-person"})
    control, s3, logs = offboard_setup(monkeypatch, tmp_path, cf)
    clients = {"cloudformation": cf, "s3": s3, "logs": logs, "sts": sts_as("jane-doe"),
               "bedrock-agentcore-control": control}
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(**clients))
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "jane-doe")
    with pytest.raises(NsError, match="belongs to another person"):
        p.cmd_offboard(None, None, True, False)
    assert asked == [] and not any(name == "delete_stack" for name, _ in cf.calls)
    control.delete_api_key_credential_provider.assert_not_called()
    control.delete_workload_identity.assert_not_called()
    s3.get_paginator.assert_not_called()
    assert (tmp_path / "config.json").exists()


def test_offboard_goes_ahead_when_the_stack_tag_is_yours(monkeypatch, tmp_path):
    cf = FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "jane-doe"})
    control, s3, logs = offboard_setup(monkeypatch, tmp_path, cf)
    clients = {"cloudformation": cf, "s3": s3, "logs": logs, "sts": sts_as("jane-doe"),
               "bedrock-agentcore-control": control}
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(**clients))
    assert p.cmd_offboard(None, None, False, True) == 0
    assert cf.calls[0][0] == "delete_stack"


def _keys_session(control, who="jane-doe"):
    return session_with(sts=sts_as(who), **{"bedrock-agentcore-control": control})


def test_store_keys_does_not_overwrite_a_provider_owned_by_someone_else():
    control = control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    control.list_tags_for_resource.return_value = {"tags": {"Owner": "jane-doe", p.IDENTITY_TAG: "Jane.Doe"}}
    with pytest.raises(NsError, match="belongs to another person"):
        p.store_keys(_keys_session(control), NAMES, "kiro-key", "gh-token")
    control.update_api_key_credential_provider.assert_not_called()
    control.create_api_key_credential_provider.assert_not_called()
    p.store_keys(_keys_session(control), NAMES, "kiro-key", "gh-token", takeover=True)
    assert control.update_api_key_credential_provider.call_count == 2


def test_store_keys_checks_every_provider_before_writing_any():
    control = control_client()
    control.get_api_key_credential_provider.side_effect = [
        control.exceptions.ResourceNotFoundException(), {"credentialProviderArn": "arn:p"}]
    control.list_tags_for_resource.return_value = {"tags": {"Owner": "someone-else"}}
    with pytest.raises(NsError, match="no owner record"):
        p.store_keys(_keys_session(control), NAMES, "kiro-key", "gh-token")
    control.create_api_key_credential_provider.assert_not_called()


def test_store_keys_fails_closed_when_the_owner_cannot_be_read():
    control = control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    control.list_tags_for_resource.side_effect = RuntimeError("AccessDenied")
    with pytest.raises(NsError, match="Couldn't check who owns"):
        p.store_keys(_keys_session(control), NAMES, "kiro-key", None)
    control.update_api_key_credential_provider.assert_not_called()


def test_store_keys_updates_a_provider_made_before_the_identity_tag_by_the_same_developer():
    control = control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    control.list_tags_for_resource.return_value = {"tags": {"Project": "ns", "Owner": "jane-doe"}}
    p.store_keys(_keys_session(control), NAMES, "kiro-key", None)
    control.update_api_key_credential_provider.assert_called_once()


def test_new_providers_are_tagged_with_the_creating_identity():
    control = control_client()
    control.get_api_key_credential_provider.side_effect = control.exceptions.ResourceNotFoundException()
    p.store_keys(_keys_session(control, "Jane.Doe"), NAMES, "kiro-key", None)
    assert control.create_api_key_credential_provider.call_args.kwargs["tags"][p.IDENTITY_TAG] == "Jane.Doe"


def test_onboard_reports_a_failed_health_check_and_exits_non_zero(onboarding, monkeypatch, capsys):
    from nightshift import doctor

    monkeypatch.setattr(doctor, "run_doctor", lambda quick: 1)
    assert p.cmd_onboard(None, None, "ns", None, 1024, 600, True) == 1
    err = capsys.readouterr().err
    assert "health check failed" in err and "You're set up" not in err
    assert Config.load().developer == "jane-doe"  # the stack exists, so the settings are kept


def test_onboard_says_set_up_when_the_health_check_passes(onboarding, monkeypatch, capsys):
    from nightshift import doctor

    monkeypatch.setattr(doctor, "run_doctor", lambda quick: 0)
    assert p.cmd_onboard(None, None, "ns", None, 1024, 600, True) == 0
    assert "You're set up" in capsys.readouterr().err


def _ecr_error(code):
    return ClientError({"Error": {"Code": code, "Message": "m"}}, "DescribeImages")


def test_upgrade_image_must_exist_in_the_registry(monkeypatch, tmp_path):
    seen, _ = upgrade_setup(monkeypatch, tmp_path)
    ecr = MagicMock()
    ecr.describe_images.side_effect = _ecr_error("ImageNotFoundException")
    monkeypatch.setattr(p, "make_session", lambda *a: session_with(ssm=MagicMock(**{
        "get_parameter.return_value": {"Parameter": {"Value": "1.dkr.ecr/ns-agent:build-4"}}}), ecr=ecr))
    with pytest.raises(NsError, match="doesn't exist in the registry"):
        p.cmd_upgrade(None, None, image_tag="build-99")
    assert "changes" not in seen


def test_registry_errors_are_reported_not_read_as_a_missing_tag():
    ecr = MagicMock()
    ecr.describe_images.side_effect = _ecr_error("AccessDeniedException")
    with pytest.raises(NsError, match="Couldn't check image tag 'build-4'"):
        p.verify_image_exists(session_with(ecr=ecr), "1.dkr.ecr/ns-agent:build-4")
    ecr.describe_images.side_effect = None
    p.verify_image_exists(session_with(ecr=ecr), "1.dkr.ecr/ns-agent:build-4")
    assert ecr.describe_images.call_args.kwargs == {"repositoryName": "ns-agent", "imageIds": [{"imageTag": "build-4"}]}


def test_build_image_refuses_a_dirty_tree_before_building(tmp_path, monkeypatch):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "cfg"))
    src = tmp_path / "kiro"
    src.mkdir()
    _git_repo(src, dirty=True)
    session = build_session([])
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    monkeypatch.setattr(p, "stack_outputs", lambda *a: pytest.fail("must refuse before any AWS call"))
    with pytest.raises(NsError, match="uncommitted changes"):
        p.admin_build_image(None, None, "ns", str(src))
    session.client("codebuild").start_build.assert_not_called()
    session.client("ssm").put_parameter.assert_not_called()


def test_build_image_on_a_dirty_tree_keeps_the_dirty_tag_when_allowed(tmp_path, monkeypatch):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    monkeypatch.setattr(p, "stack_outputs", lambda *a: {"BucketName": "bkt", "ImageBuildProject": "proj",
                                                         "ImageRepositoryUri": "1.dkr.ecr/ns"})
    src = tmp_path / "kiro"
    src.mkdir()
    _git_repo(src, dirty=True)
    session = build_session([{"currentPhase": "COMPLETED", "buildStatus": "SUCCEEDED", "buildNumber": 7}])
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    assert p.admin_build_image(None, None, "ns", str(src), allow_dirty=True) == 0
    env = session.client("codebuild").start_build.call_args.kwargs["environmentVariablesOverride"][0]["value"]
    assert env.endswith("-dirty")


def test_upgrade_does_not_delete_a_failed_stack_it_cannot_recreate():
    cf = FakeCloudFormation("ROLLBACK_COMPLETE")
    with pytest.raises(NsError, match="ns onboard"):
        p.deploy_stack(session_with(cloudformation=cf), "s", "{}", {"DeveloperName": None, "ImageUri": "i"}, {})
    assert cf.calls == []


def test_takeover_retags_the_key_providers():
    control = control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    p.store_keys(_keys_session(control), NAMES, "kiro-key", "gh-token", takeover=True)
    assert control.tag_resource.call_count == 2
    tags = control.tag_resource.call_args.kwargs["tags"]
    assert tags[p.IDENTITY_TAG] == "jane-doe"


def test_build_image_survives_a_denied_parameter_write(image_source, monkeypatch, capsys):
    session = build_session([{"currentPhase": "COMPLETED", "buildStatus": "SUCCEEDED", "buildNumber": 7}])
    session.client("ssm").put_parameter.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "PutParameter")
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    assert p.admin_build_image(None, None, "ns", str(image_source)) == 0
    assert "build succeeded" in capsys.readouterr().err


def test_failed_build_reports_itself_when_the_log_cannot_be_read(image_source, monkeypatch):
    session = build_session([{"currentPhase": "BUILD", "buildStatus": "FAILED",
                              "logs": {"groupName": "g", "streamName": "s"}}])
    session.client("logs").get_log_events.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "Get")
    monkeypatch.setattr(p, "make_session", lambda *a: session)
    with pytest.raises(NsError, match="Image build FAILED"):
        p.admin_build_image(None, None, "ns", str(image_source))


# ------------------------------------------------------------------ round 3


def test_reonboarding_keeps_every_parameter_the_user_did_not_give(onboarding):
    p.cmd_onboard(None, None, "ns", None, None, None, False, aws_access=None)
    params = onboarding["deploys"][0][1]
    for key in ("MemoryMiB", "IdleTimeoutSeconds", "AwsAccess", "MaxLifetimeSeconds",
                "ActivityAlarmHourlyGbHours", "JobTimeoutSeconds", "ActivityAlarmGbHours"):
        assert key in params and params[key] is None, key
    assert Config.load().idle_timeout == 3600


def test_upgrade_keeps_the_hourly_alarm_and_job_timeout(monkeypatch):
    seen = {}
    monkeypatch.setattr(p, "_stack_tags", lambda *a: {})
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: True)
    monkeypatch.setattr(p, "deploy_stack", lambda session, stack, template, params, tags, **kw:
                        seen.update(params) or {"RuntimeArn": "arn:x:runtime/r"})
    p._deploy_developer(MagicMock(), p.Names("ns", "jane"), {"ImageUri": "i"})
    assert seen["ActivityAlarmHourlyGbHours"] is None and seen["JobTimeoutSeconds"] is None


@pytest.mark.parametrize("budget", [0.004, 0.001])
def test_a_budget_that_rounds_to_zero_is_rejected_clearly(budget):
    with pytest.raises(NsError, match="at least 0.01"):
        p.cost_guardrail_params(budget, "a@b.ca")


def test_a_failed_first_deploy_tells_the_user_to_run_onboard_again(onboarding, monkeypatch, capsys):
    def boom(*a, **k):
        raise NsError("Stack ended in ROLLBACK_COMPLETE")

    monkeypatch.setattr(p, "deploy_stack", boom)
    with pytest.raises(NsError):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    captured = capsys.readouterr()
    assert "Run `ns onboard` again" in captured.out + captured.err


# ---- onboarding: Region, base stack, identity, budget, Bedrock parameters, GitHub reachability


def test_supported_regions_match_the_base_template():
    text = (Path(p.__file__).parent / "templates" / "base.yaml").read_text()
    block = text.split("AgentCoreAZs:")[1].split("Resources:")[0]
    assert set(re.findall(r"^    ([a-z]+-[a-z]+-\d):", block, re.MULTILINE)) == set(p.SUPPORTED_REGIONS)


def test_onboard_refuses_an_unsupported_region_before_any_prompt(onboarding, monkeypatch):
    onboarding["session"].region_name = "ap-south-1"
    monkeypatch.setattr(p, "_prompt_keys", lambda *a, **k: pytest.fail("prompted"))
    with pytest.raises(NsError, match="ap-south-1.*eu-west-1.*ca-central-1"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    assert onboarding["stored"] == []


def test_deploy_base_checks_the_region_first(monkeypatch):
    session = session_with()
    session.region_name = "sa-east-1"
    monkeypatch.setattr(p, "_admin_session", lambda *a: session)
    with pytest.raises(NsError, match="sa-east-1 isn't supported"):
        p.admin_deploy_base(None, None, "ns")


def test_onboard_without_a_base_stack_says_what_to_do(onboarding, monkeypatch):
    def missing(*a):
        raise NsError("Stack ns-base doesn't exist in ca-central-1.")

    monkeypatch.setattr(p, "stack_outputs", missing)
    with pytest.raises(NsError, match="ns admin deploy-base.*ns admin build-image.*ask your lead"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)


@pytest.mark.parametrize("arn", ["arn:aws:sts::1:assumed-role/R/botocore-session-1712345678",
                                 "arn:aws:sts::1:assumed-role/R/i-0123456789abcdef0",
                                 "arn:aws:iam::111122223333:root"])
def test_an_unstable_identity_needs_name(onboarding, arn):
    onboarding["session"].client("sts").get_caller_identity.return_value["Arn"] = arn
    with pytest.raises(NsError, match="--name"):
        p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    assert onboarding["deploys"] == []
    p.cmd_onboard(None, None, "ns", "jane", 1024, 600, False)  # an explicit name works
    assert onboarding["deploys"][0][0] == "ns-dev-jane"


def _terminal(monkeypatch, answers):
    monkeypatch.setattr(p, "_choose_engines", lambda previous: ["claude"])
    monkeypatch.setattr(p.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))


def test_onboard_asks_for_a_budget_with_a_suggestion(onboarding, monkeypatch):
    _terminal(monkeypatch, ["", "me@example.com"])
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, yes=True)
    params = onboarding["deploys"][0][1]
    assert params["MonthlyBudgetUsd"] == "100" and params["BudgetAlertEmail"] == "me@example.com"


def test_onboard_never_asks_when_a_budget_exists(onboarding, monkeypatch):
    _terminal(monkeypatch, [])  # any input() call would raise IndexError
    monkeypatch.setattr(p, "_stack_status", lambda *a: "CREATE_COMPLETE")
    monkeypatch.setattr(p, "_stack_tags", lambda *a: {p.IDENTITY_TAG: "jane-doe"})
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"MonthlyBudgetUsd": "50", "BudgetAlertEmail": "a@b.ca"})
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, yes=True)
    params = onboarding["deploys"][0][1]
    assert params["MonthlyBudgetUsd"] is None and params["BudgetAlertEmail"] is None


def test_onboard_keeps_and_never_resets_the_bedrock_parameters(onboarding):
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False)
    params = onboarding["deploys"][0][1]
    assert {k: params[k] for k in ("BedrockRegion", "BedrockProfilePrefix", "JobMaxUsd")} == \
        {"BedrockRegion": None, "BedrockProfilePrefix": None, "JobMaxUsd": None}


def test_upgrade_keeps_the_bedrock_parameters(monkeypatch):
    seen = {}

    class CF:
        def __getattr__(self, name):
            raise AssertionError(name)

    monkeypatch.setattr(p, "_stack_tags", lambda *a: {})
    monkeypatch.setattr(p, "identity_name", lambda s: "x")
    monkeypatch.setattr(p, "deploy_stack", lambda s, st, t, params, tags, **kw: seen.update(params) or {"RuntimeArn": "a"})
    monkeypatch.setattr(p, "ensure_log_retention", lambda *a: True)
    p._deploy_developer(None, p.Names("ns", "jane"), {"ImageUri": "i"})
    assert all(seen[k] is None for k in ("BedrockRegion", "BedrockProfilePrefix", "JobMaxUsd"))


@pytest.mark.parametrize("failure", [
    p.urllib.error.URLError(OSError(-2, "Name or service not known")), TimeoutError("timed out")])
def test_github_check_reports_an_unreachable_network_in_one_line(monkeypatch, failure):
    def boom(*a, **k):
        raise failure

    monkeypatch.setattr(p.urllib.request, "urlopen", boom)
    with pytest.raises(NsError, match="Couldn't reach github.com.*network"):
        p.check_github_token("t")


def test_github_check_only_calls_401_a_rejected_token(monkeypatch):
    def boom(*a, **k):
        raise p.urllib.error.HTTPError("u", 403, "x", {}, None)

    monkeypatch.setattr(p.urllib.request, "urlopen", boom)
    with pytest.raises(NsError, match="HTTP 403") as caught:
        p.check_github_token("t")
    assert "rejected" not in str(caught.value)
