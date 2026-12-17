"""cmd_onboard with autospec'd collaborators: a signature change in any of them fails here."""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest

from nightshift import provisioning as p
from nightshift.config import Config, NsError


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    session = MagicMock()
    session.region_name = "ca-central-1"
    client = session.client.return_value
    client.get_caller_identity.return_value = {"Account": "123456789012",
                                               "Arn": "arn:aws:sts::1:assumed-role/r/jane.doe"}
    client.get_parameter.return_value = {"Parameter": {"Value": "img:build-3"}}
    mocks = {}
    with ExitStack() as stack:
        for name, value in [("make_session", session), ("stack_outputs", {"BucketName": "bkt"}),
                            ("check_name_is_yours", None), ("_prompt_keys", ("kiro", "gh", "jane", None)),
                            ("store_keys", None), ("check_key_providers", None), ("_git_config", None), ("ensure_log_retention", True),
                            ("deploy_stack", {"RuntimeArn": "arn:x:runtime/rt-9"})]:
            mocks[name] = stack.enter_context(patch.object(p, name, autospec=True, return_value=value))
        yield mocks


def test_onboard_passes_every_stack_parameter(world):
    assert p.cmd_onboard("work", None, "ns", None, 2048, 900, False, aws_access="view") == 0
    (call,) = world["deploy_stack"].call_args_list
    session, stack, _template, params, tags = call.args
    names = p.Names("ns", "jane-doe")
    assert session is world["make_session"].return_value and stack == names.stack == "ns-dev-jane-doe"
    assert params == {
        "Prefix": "ns", "DeveloperName": "jane-doe", "RuntimeName": names.runtime, "GitHubUsername": "jane",
        "GitUserName": "jane", "GitUserEmail": "jane@users.noreply.github.com", "ImageUri": "img:build-3",
        "MemoryMiB": "2048", "IdleTimeoutSeconds": "900", "AwsAccess": "view",
        # None keeps an existing stack's values on a re-onboard
        "MaxLifetimeSeconds": None, "MonthlyBudgetUsd": None, "BedrockBudgetUsd": None, "BudgetAlertEmail": None,
        "ActivityAlarmGbHours": None, "ActivityAlarmHourlyGbHours": None, "JobTimeoutSeconds": None,
        "BedrockRegion": None, "BedrockProfilePrefix": None, "JobMaxUsd": None,
    }
    assert tags["Project"] == "ns" and tags["Owner"] == "jane-doe"


@pytest.mark.parametrize("takeover", [False, True])
def test_onboard_hands_takeover_to_the_name_check_and_to_store_keys(world, takeover):
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, takeover=takeover)
    session = world["make_session"].return_value
    names = p.Names("ns", "jane-doe")
    world["check_name_is_yours"].assert_called_once_with(session, names, takeover)
    world["store_keys"].assert_called_once_with(session, names, "kiro", "gh", takeover)


def test_onboard_budget_flags_reach_the_stack(world):
    p.cmd_onboard(None, None, "ns", None, 1024, 600, False, monthly_budget=25.0, budget_email="a@b.ca")
    params = world["deploy_stack"].call_args.args[3]
    assert params["MonthlyBudgetUsd"] == "25" and params["BudgetAlertEmail"] == "a@b.ca"


def test_onboard_saves_the_config(world):
    p.cmd_onboard("work", None, "ns", None, 1024, 600, False)
    cfg = Config.load()
    assert (cfg.profile, cfg.bucket, cfg.stack, cfg.idle_timeout) == ("work", "bkt", "ns-dev-jane-doe", 600)
    world["ensure_log_retention"].assert_called_once_with(world["make_session"].return_value, "arn:x:runtime/rt-9")


@pytest.mark.parametrize("amount,expected", [(0.005, "0.01"), (1_000_000, "1000000")])
def test_cost_guardrail_amount_formatting(amount, expected):
    assert p.cost_guardrail_params(amount, "a@b.ca")["MonthlyBudgetUsd"] == expected


def test_a_budget_below_one_cent_is_not_reported_as_missing():
    with pytest.raises(NsError, match="at least 0.01"):
        p.cost_guardrail_params(0.004, "a@b.ca")
