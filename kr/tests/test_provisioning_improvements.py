"""Provisioning improvements: bounded retrying wait, offboard ownership, lifetime rule, runtime name clashes."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import test_provisioning as tp
from botocore.exceptions import ClientError

from kiro_remote import provisioning as p
from kiro_remote.config import KrError

onboarding = tp.onboarding  # fixture, reused


def throttle():
    return ClientError({"Error": {"Code": "Throttling", "Message": "slow down"}}, "DescribeStackEvents")


class FlakyCf(tp.WaitingCloudFormation):
    def __init__(self, statuses, fail_times):
        super().__init__(statuses, [])
        self.fail_times = fail_times

    def describe_stack_events(self, StackName):
        if self.fail_times:
            self.fail_times -= 1
            raise throttle()
        return {"StackEvents": []}


def test_wait_survives_a_throttled_describe(monkeypatch):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    tp.REAL_WAIT(FlakyCf(["CREATE_COMPLETE"], 2), "s", p.time.time())


def test_wait_gives_up_after_repeated_errors(monkeypatch):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    with pytest.raises(ClientError):
        tp.REAL_WAIT(FlakyCf(["CREATE_COMPLETE"], 99), "s", p.time.time())


def test_wait_has_a_deadline(monkeypatch):
    monkeypatch.setattr(p.time, "sleep", lambda s: None)
    cf = tp.WaitingCloudFormation(["UPDATE_IN_PROGRESS"] * 50, [])
    with pytest.raises(KrError, match="Stopped waiting"):
        tp.REAL_WAIT(cf, "s", p.time.time(), timeout=-1)


def test_log_retention_follows_pagination():
    arn = "arn:aws:bedrock-agentcore:ca-central-1:1:runtime/kr_jane-AbC"
    group = "/aws/bedrock-agentcore/runtimes/kr_jane-AbC-DEFAULT"
    logs = MagicMock()
    logs.exceptions.ClientError = ClientError
    logs.describe_log_groups.side_effect = [
        {"logGroups": [{"logGroupName": group + "-other"}], "nextToken": "t"},
        {"logGroups": [{"logGroupName": group}]}]
    assert p.ensure_log_retention(tp.session_with(logs=logs), arn)
    logs.put_retention_policy.assert_called_once_with(logGroupName=group, retentionInDays=30)
    assert logs.describe_log_groups.call_args_list[1].kwargs["nextToken"] == "t"


@pytest.mark.parametrize(("lifetime", "timeout", "ok"), [
    (None, None, True), ("28800", "27000", True), ("3600", "1800", True), ("3599", "1800", False),
    ("28800", "27001", False), ("60", None, False)])
def test_lifetime_must_exceed_the_job_timeout_by_30_minutes(lifetime, timeout, ok):
    if ok:
        p.check_lifetime(lifetime, timeout)
    else:
        with pytest.raises(KrError, match="MaxLifetimeSeconds"):
            p.check_lifetime(lifetime, timeout)


def test_onboard_rejects_a_bad_lifetime_before_storing_keys(onboarding, monkeypatch):
    cf = tp.FakeCloudFormation("CREATE_COMPLETE", tags={p.IDENTITY_TAG: "jane-doe"})
    sts = tp.sts_as("jane-doe")
    sts.get_caller_identity.return_value["Account"] = "1"
    onboarding["session"].client.side_effect = lambda name, **kw: {
        "sts": sts, "ssm": onboarding["ssm"], "cloudformation": cf}[name]
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"MaxLifetimeSeconds": "100", "JobTimeoutSeconds": "27000"})
    with pytest.raises(KrError, match="MaxLifetimeSeconds"):
        p.cmd_onboard(None, None, "kr", "jane-doe", 1024, 600, False)
    assert onboarding["stored"] == [] and onboarding["deploys"] == []


def test_upgrade_rejects_a_bad_lifetime(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    tp.saved_config().save()
    ssm = MagicMock()
    ssm.get_parameter.return_value = {"Parameter": {"Value": "img:build-3"}}
    monkeypatch.setattr(p, "make_session", lambda *a: tp.session_with(ssm=ssm))
    monkeypatch.setattr(p, "_stack_parameters", lambda *a: {"MaxLifetimeSeconds": "100", "JobTimeoutSeconds": "27000"})
    monkeypatch.setattr(p, "describe_image", lambda *a: "x")
    with pytest.raises(KrError, match="MaxLifetimeSeconds"):
        p.cmd_upgrade(None, None)


def test_runtime_names_clash_across_prefixes():
    assert p.Names("kr-a", "b").runtime == p.Names("kr", "a-b").runtime
    assert p.Names("kr", "jane-doe").runtime == "kr_jane_doe"  # existing names stay


def runtime_session(existing_names, stack_status):
    control = MagicMock()
    control.get_paginator.return_value.paginate.return_value = [
        {"agentRuntimes": [{"agentRuntimeName": n} for n in existing_names]}]
    return tp.session_with(cloudformation=tp.FakeCloudFormation(stack_status),
                           **{"bedrock-agentcore-control": control})


def test_a_new_stack_whose_runtime_name_is_taken_is_refused():
    with pytest.raises(KrError, match="already used by another stack"):
        p.check_runtime_name_is_free(runtime_session(["kr_a_b"], None), p.Names("kr-a", "b"))


def test_an_existing_stack_keeps_its_own_runtime_name():
    p.check_runtime_name_is_free(runtime_session(["kr_a_b"], "CREATE_COMPLETE"), p.Names("kr", "a-b"))


def test_runtime_name_check_is_skipped_without_list_access():
    control = MagicMock()
    control.get_paginator.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "ListAgentRuntimes")
    session = tp.session_with(cloudformation=tp.FakeCloudFormation(None), **{"bedrock-agentcore-control": control})
    p.check_runtime_name_is_free(session, p.Names("kr", "a"))


def test_offboard_with_the_stack_gone_keeps_providers_owned_by_someone_else(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    tp.saved_config().save()
    control = tp.control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    control.list_tags_for_resource.return_value = {"tags": {p.IDENTITY_TAG: "someone-else"}}
    monkeypatch.setattr(p, "make_session", lambda *a: tp.session_with(
        cloudformation=tp.FakeCloudFormation(None), logs=tp.logs_mock(), sts=tp.sts_as("jane-doe"),
        **{"bedrock-agentcore-control": control}))
    assert p.cmd_offboard(None, None, False, True) == 1
    control.delete_api_key_credential_provider.assert_not_called()
    control.delete_workload_identity.assert_not_called()
    assert (tmp_path / "config.json").exists()


def test_offboard_with_the_stack_gone_deletes_providers_that_are_mine(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    tp.saved_config().save()
    control = tp.control_client()
    control.get_api_key_credential_provider.return_value = {"credentialProviderArn": "arn:p"}
    control.list_tags_for_resource.return_value = {"tags": {p.IDENTITY_TAG: "jane-doe"}}
    monkeypatch.setattr(p, "make_session", lambda *a: tp.session_with(
        cloudformation=tp.FakeCloudFormation(None), logs=tp.logs_mock(), sts=tp.sts_as("jane-doe"),
        **{"bedrock-agentcore-control": control}))
    assert p.cmd_offboard(None, None, False, True) == 0
    assert control.delete_api_key_credential_provider.call_count == 2
