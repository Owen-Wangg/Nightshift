"""Regression tests for the provisioning audit: prefix validation and stack state checked before side effects."""

from __future__ import annotations

import re

import pytest
import test_provisioning as tp

from kiro_remote import provisioning as p
from kiro_remote.config import KrError

TEMPLATES, FakeCloudFormation, sts_as = tp.TEMPLATES, tp.FakeCloudFormation, tp.sts_as
onboarding = tp.onboarding  # the fixture, reused


@pytest.mark.parametrize("prefix", ["Kr", "", "1kr", "kr_x", "k" * 16, "kr base"])
def test_bad_prefix_is_rejected_before_any_aws_call(prefix, onboarding):
    with pytest.raises(KrError, match="--prefix"):
        p.cmd_onboard(None, None, prefix, None, 1024, 600, False)
    assert onboarding["stored"] == [] and onboarding["deploys"] == []
    with pytest.raises(KrError, match="--prefix"):
        p.admin_deploy_base(None, None, prefix)
    with pytest.raises(KrError, match="--prefix"):
        p.admin_build_image(None, None, prefix, None)


def test_prefix_rule_matches_both_templates():
    for name in ("base.yaml", "developer.yaml"):
        text = (TEMPLATES / name).read_text()
        pattern = re.search(r'Prefix:\n(?:.*\n)*?\s+AllowedPattern: "\^(.+)\$"', text).group(1)
        assert pattern == p._PREFIX.pattern


@pytest.mark.parametrize("status", ["UPDATE_IN_PROGRESS", "UPDATE_ROLLBACK_FAILED", "DELETE_FAILED"])
def test_onboard_checks_the_stack_state_before_storing_keys(onboarding, status):
    cf = FakeCloudFormation(status, tags={p.IDENTITY_TAG: "jane-doe"})
    sts = sts_as("jane-doe")
    sts.get_caller_identity.return_value["Account"] = "1"
    ssm = onboarding["ssm"]
    onboarding["session"].client.side_effect = lambda name, **kw: {"cloudformation": cf, "sts": sts, "ssm": ssm}[name]
    with pytest.raises(KrError, match=status):
        p.cmd_onboard(None, None, "kr", None, 1024, 600, False)
    assert onboarding["stored"] == [] and onboarding["deploys"] == []
