"""Properties of the CloudFormation templates that were changed by the IAM and cost audit."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

TEMPLATES = Path(__file__).resolve().parents[1] / "src" / "kiro_remote" / "templates"


class _Loader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    suffix = suffix if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node, deep=True)}
    return {suffix: loader.construct_mapping(node, deep=True)}


_Loader.add_multi_constructor("!", _tag)


def _load(name):
    return yaml.load((TEMPLATES / name).read_text(encoding="utf-8"), Loader=_Loader)


@pytest.fixture(name="base", scope="module")
def _base():
    return _load("base.yaml")["Resources"]


@pytest.fixture(name="dev", scope="module")
def _dev():
    return _load("developer.yaml")


def _statements(role, policy_name=None):
    policies = role["Properties"]["Policies"]
    return {s["Sid"]: s for p in policies for s in p["PolicyDocument"]["Statement"]}


def test_runtime_trust_is_limited_to_this_runtime_name(dev):
    role = dev["Resources"]["RuntimeRole"]
    condition = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]
    assert "aws:SourceAccount" in condition["StringEquals"]
    arn = condition["ArnLike"]["aws:SourceArn"]["Fn::Sub"]
    assert ":runtime/${RuntimeName}-*" in arn
    assert not arn.endswith(":*")


def test_s3_files_role_is_limited_to_agents_prefix(base):
    statements = _statements(base["S3FilesRole"])
    objects = statements["AgentsObjects"]
    assert objects["Resource"] == {"Fn::Sub": "${Bucket.Arn}/agents/*"}
    assert {"s3:GetObject*", "s3:PutObject*", "s3:DeleteObject*"} <= set(objects["Action"])
    for sid in ("BucketList", "AgentsObjects"):
        assert statements[sid]["Condition"]["StringEquals"] == {"aws:ResourceAccount": {"Ref": "AWS::AccountId"}}
    for statement in statements.values():
        if statement["Effect"] != "Allow" or not any(a.startswith("s3:") for a in statement["Action"]):
            continue
        if statement is statements["BucketList"]:
            assert set(statement["Action"]) <= {"s3:ListBucket", "s3:ListBucketVersions", "s3:GetBucketLocation"}
            continue
        assert statement["Resource"] == {"Fn::Sub": "${Bucket.Arn}/agents/*"}


def test_lifecycle_expires_job_folders_and_aborts_multipart_uploads(base):
    rules = {r["Id"]: r for r in base["Bucket"]["Properties"]["LifecycleConfiguration"]["Rules"]}
    jobs = rules["expire-job-folders"]
    assert jobs["Status"] == "Enabled"
    assert jobs["Prefix"] == "agents/users/"
    assert jobs["ExpirationInDays"] >= 30  # kr-remote prunes after JOB_KEEP_DAYS = 30
    assert jobs["AbortIncompleteMultipartUpload"]["DaysAfterInitiation"] <= 7
    assert rules["expire-old-versions"]["AbortIncompleteMultipartUpload"]["DaysAfterInitiation"] <= 7


def test_hourly_cost_alarm_next_to_the_daily_one(dev):
    resources = dev["Resources"]
    daily, hourly = resources["RuntimeActivityAlarm"]["Properties"], resources["RuntimeActivityHourlyAlarm"]["Properties"]
    assert daily["Period"] == 86400
    assert hourly["Period"] == 3600
    assert hourly["MetricName"] == daily["MetricName"]
    assert hourly["Dimensions"] == daily["Dimensions"]
    assert hourly["Threshold"] == {"Ref": "ActivityAlarmHourlyGbHours"}
    assert hourly["AlarmActions"] == daily["AlarmActions"]
    assert resources["RuntimeActivityHourlyAlarm"]["Condition"] == "CostGuardrails"
    assert dev["Parameters"]["ActivityAlarmHourlyGbHours"]["Default"] > 0


def test_job_timeout_is_below_the_session_lifetime(dev):
    environment = dev["Resources"]["Runtime"]["Properties"]["EnvironmentVariables"]
    assert environment["KR_JOB_TIMEOUT"] == {"Ref": "JobTimeoutSeconds"}
    parameters = dev["Parameters"]
    assert parameters["JobTimeoutSeconds"]["Default"] <= parameters["MaxLifetimeSeconds"]["Default"] - 1800


def test_runtime_secret_access_stays_on_the_developers_own_secrets(dev):
    statements = _statements(dev["Resources"]["RuntimeRole"])
    resources = statements["OwnTokenVaultSecrets"]["Resource"]
    assert len(resources) == 2
    assert all("${Prefix}-${DeveloperName}-" in r["Fn::Sub"] and r["Fn::Sub"].endswith("-????????-??????") for r in resources)


def test_s3_files_role_covers_documented_version_tagging_actions(base):
    # The S3 Files prerequisites policy uses wildcards because S3 Files calls s3:GetObjectVersionTagging etc.
    actions = _statements(base["S3FilesRole"])["AgentsObjects"]["Action"]
    assert "s3:GetObject*" in actions and "s3:PutObject*" in actions
    assert "*" not in actions and "s3:*" not in actions


def test_nfs_is_open_only_to_the_security_group_itself(base):
    sg = base["SecurityGroup"]["Properties"]
    assert not sg.get("SecurityGroupIngress")
    rule = base["SecurityGroupNfsIngress"]["Properties"]
    assert rule["SourceSecurityGroupId"] == {"Ref": "SecurityGroup"}
    assert "CidrIp" not in rule
    assert rule["FromPort"] == rule["ToPort"] == 2049


def test_image_builds_run_one_at_a_time(base):
    assert base["ImageBuild"]["Properties"]["ConcurrentBuildLimit"] == 1


def test_nat_waits_for_the_internet_gateway_attachment(base):
    assert base["NatGateway"]["DependsOn"] == "VPCGatewayAttachment"
    assert base["NatEIP"]["DependsOn"] == "VPCGatewayAttachment"


def test_vpc_cidr_must_be_a_slash_16():
    import re

    template = _load("base.yaml")
    pattern = template["Parameters"]["VpcCidr"]["AllowedPattern"]
    assert re.fullmatch(pattern, template["Parameters"]["VpcCidr"]["Default"])
    assert re.fullmatch(pattern, "10.0.0.0/16")
    assert not re.fullmatch(pattern, "10.0.0.0/20")
    assert not re.fullmatch(pattern, "10.0.0.0/22")


def test_flow_log_role_resource_is_the_group_arn_without_extra_suffix(base):
    policy = base["FlowLogRole"]["Properties"]["Policies"][0]["PolicyDocument"]
    assert policy["Statement"][0]["Resource"] == {"Fn::GetAtt": "FlowLogGroup.Arn"}


def test_bucket_cleans_up_delete_markers_and_job_versions(base):
    rules = {r["Id"]: r for r in base["Bucket"]["Properties"]["LifecycleConfiguration"]["Rules"]}
    assert rules["remove-expired-delete-markers"]["ExpiredObjectDeleteMarker"] is True
    assert rules["expire-job-folders"]["NoncurrentVersionExpiration"]["NoncurrentDays"] <= 2


def test_s3_traffic_uses_a_gateway_endpoint_on_the_private_route_table(base):
    props = base["S3GatewayEndpoint"]["Properties"]
    assert props["VpcEndpointType"] == "Gateway"
    assert props["RouteTableIds"] == [{"Ref": "PrivateRouteTable"}]


def test_view_guard_denies_every_bucket_listing_action(dev):
    guard = dev["Resources"]["AwsViewGuard"]["Properties"]["PolicyDocument"]["Statement"][0]
    assert {"s3:ListBucket", "s3:ListBucketVersions", "s3:ListBucketMultipartUploads"} <= set(guard["Action"])


@pytest.mark.parametrize("name", ["base.yaml", "developer.yaml"])
def test_arns_use_the_partition_pseudo_parameter(name):
    assert "arn:aws:" not in (TEMPLATES / name).read_text(encoding="utf-8")


def test_runtime_has_no_dependson_on_the_conditional_view_guard(dev):
    # cfn-lint E3005: a DependsOn on a resource that exists only under a condition is invalid.
    assert "DependsOn" not in dev["Resources"]["Runtime"]


def test_root_access_and_log_group_listing_stay_scoped_as_documented(dev):
    statements = {
        s["Sid"]: s
        for s in dev["Resources"]["RuntimeRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    }
    mount = statements["S3FilesMountOwnAccessPointOnly"]
    assert "s3files:ClientRootAccess" in mount["Action"]
    assert "s3files:AccessPointArn" in mount["Condition"]["StringEquals"]
    assert statements["LogsDescribe"]["Action"] == "logs:DescribeLogGroups"


def test_bucket_policy_denies_tls_below_1_2(base):
    statements = base["BucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
    deny = next(s for s in statements if s.get("Sid") == "RequireTls12")
    assert deny["Effect"] == "Deny" and deny["Action"] == "s3:*"
    assert deny["Condition"] == {"NumericLessThan": {"s3:TlsVersion": 1.2}}


def test_alarm_descriptions_mention_the_memory_assumption_and_metric_delay(dev):
    parameters = dev["Parameters"]
    assert "MemoryMiB" in parameters["ActivityAlarmGbHours"]["Description"]
    hourly = parameters["ActivityAlarmHourlyGbHours"]["Description"]
    assert "MemoryMiB" in hourly and "late" in hourly
