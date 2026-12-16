"""WP2: guided, retry-safe onboard, Bedrock budget, cost tags, ns wording."""

from __future__ import annotations

import re
import sys
from contextlib import ExitStack
from importlib import resources
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError, ProfileNotFound

from nightshift import aws, cli
from nightshift import provisioning as p
from nightshift.config import Config, KrError


def _all(capsys) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("KR_ENGINES", "claude")
    session = MagicMock()
    session.region_name = "ca-central-1"
    client = session.client.return_value
    client.get_caller_identity.return_value = {"Account": "123456789012",
                                               "Arn": "arn:aws:sts::1:assumed-role/r/jane.doe"}
    client.get_parameter.return_value = {"Parameter": {"Value": "img:build-3"}}
    order: list[str] = []
    mocks = {"order": order}
    with ExitStack() as stack:
        for name, value in [("make_session", session), ("stack_outputs", {"BucketName": "bkt"}),
                            ("check_name_is_yours", None), ("check_runtime_name_is_free", None),
                            ("_prompt_keys", ("kiro", "gh", "jane", None)), ("_check_provider_is_yours", True),
                            ("store_keys", None), ("_git_config", None), ("ensure_log_retention", True),
                            ("_stack_status", None),
                            ("deploy_stack", {"RuntimeArn": "arn:x:runtime/rt-9"})]:
            mocks[name] = stack.enter_context(patch.object(p, name, autospec=True, return_value=value))
        mocks["deploy_stack"].side_effect = lambda *a, **k: order.append("deploy") or {"RuntimeArn": "arn:x:runtime/rt-9"}
        mocks["store_keys"].side_effect = lambda *a, **k: order.append("store")
        yield mocks


def test_every_template_parameter_is_in_the_keep_list():
    text = resources.files("nightshift").joinpath("templates/developer.yaml").read_text(encoding="utf-8")
    block = text.split("\nParameters:\n", 1)[1].split("\n\n", 1)[0]
    block = re.split(r"\n(?=[A-Za-z])", block)[0]
    in_template = set(re.findall(r"^  ([A-Za-z0-9]+):\s*$", block, re.MULTILINE))
    assert in_template and "BedrockBudgetUsd" in in_template
    assert in_template == set(p.DEVELOPER_PARAMETERS)


def test_bedrock_budget_params():
    assert p.bedrock_budget_params(None, None) == {}
    assert p.bedrock_budget_params(50, "a@b.co") == {"BedrockBudgetUsd": "50"}
    assert p.bedrock_budget_params(0, None) == {"BedrockBudgetUsd": "0"}
    with pytest.raises(KrError, match="email"):
        p.bedrock_budget_params(50, "")
    with pytest.raises(KrError, match="between"):
        p.bedrock_budget_params(-1, "a@b.co")


def test_onboard_keeps_and_sets_the_bedrock_budget(world):
    p.cmd_onboard(None, None, "kr", None, None, None, False, bedrock_budget=None)
    assert world["deploy_stack"].call_args.args[3]["BedrockBudgetUsd"] is None
    p.cmd_onboard(None, None, "kr", None, None, None, False, monthly_budget=10, budget_email="a@b.co",
                  bedrock_budget=25)
    assert world["deploy_stack"].call_args.args[3]["BedrockBudgetUsd"] == "25"


def test_onboard_bedrock_budget_without_any_email_is_refused(world):
    with pytest.raises(KrError, match="--bedrock-budget needs an email"):
        p.cmd_onboard(None, None, "kr", None, None, None, False, bedrock_budget=25)
    world["deploy_stack"].assert_not_called()


def test_upgrade_sets_the_bedrock_budget_and_keeps_the_rest(monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    Config(profile=None, region="ca-central-1", prefix="kr", developer="jane", github_user="jane", bucket="b",
           runtime_arn="arn:x:runtime/r", stack="kr-dev-jane").save()
    with patch.object(p, "make_session"), \
            patch.object(p, "_stack_parameters", return_value={"BudgetAlertEmail": "a@b.co", "ImageUri": "img:build-3"}), \
            patch.object(p, "describe_image", return_value="x"), \
            patch.object(p, "_deploy_developer", return_value=p.DeployResult()) as deploy:
        p.make_session.return_value.client.return_value.get_parameter.return_value = {"Parameter": {"Value": "img:build-3"}}
        assert p.cmd_upgrade(None, None, bedrock_budget=40) == 0
    assert deploy.call_args.args[2]["BedrockBudgetUsd"] == "40"


def test_deploy_developer_passes_every_parameter(monkeypatch):
    seen = {}
    monkeypatch.setattr(p, "_stack_tags", lambda *a: {})
    monkeypatch.setattr(p, "identity_name", lambda s: "me")
    monkeypatch.setattr(p, "deploy_stack", lambda s, st, t, params, tags, wait=True: seen.update(params) or {})
    p._deploy_developer(MagicMock(), p.Names("kr", "jane"), {"ImageUri": "x"}, wait=False)
    assert set(seen) == set(p.DEVELOPER_PARAMETERS) and seen["BedrockBudgetUsd"] is None and seen["ImageUri"] == "x"


def test_cost_tags_are_activated(capsys):
    session = MagicMock()
    session.client.return_value.update_cost_allocation_tags_status.return_value = {}
    assert p.activate_cost_tags(session) is True
    ce = session.client.return_value
    session.client.assert_called_with("ce", region_name="us-east-1")
    assert ce.update_cost_allocation_tags_status.call_args.kwargs["CostAllocationTagsStatus"] == [
        {"TagKey": "Owner", "Status": "Active"}, {"TagKey": "Project", "Status": "Active"}]


def test_cost_tags_denied_prints_the_console_step(capsys):
    session = MagicMock()
    session.client.return_value.update_cost_allocation_tags_status.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "UpdateCostAllocationTagsStatus")
    assert p.activate_cost_tags(session) is False
    out = _all(capsys)
    assert "Billing console" in out and "Owner" in out and "isn't allowed" in out


def test_a_bad_token_is_asked_for_again_then_accepted(monkeypatch, capsys):
    monkeypatch.delenv("KR_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("KR_KIRO_API_KEY", "k")
    answers = iter(["bad1", "bad2", "good"])
    monkeypatch.setattr(p, "_ask_secret", lambda prompt: next(answers))

    def check(token, retry="ns keys"):
        if token != "good":
            raise KrError("GitHub rejected that token (HTTP 401): x")
        return "jane", None

    monkeypatch.setattr(p, "check_github_token", check)
    assert p._prompt_keys(None, kiro="skip", retry="ns onboard")[1:3] == ("good", "jane")
    out = _all(capsys)
    assert "settings/personal-access-tokens" in out and "Contents and Pull requests" in out


def test_three_bad_tokens_fail_and_name_the_retry_command(monkeypatch):
    monkeypatch.delenv("KR_GITHUB_TOKEN", raising=False)
    calls = []
    monkeypatch.setattr(p, "_ask_secret", lambda prompt: calls.append(1) or "bad")
    monkeypatch.setattr(p, "check_github_token", lambda t, retry="ns keys": (_ for _ in ()).throw(
        KrError(f"GitHub rejected that token (HTTP 401): run `{retry}` again")))
    with pytest.raises(KrError, match="ns onboard"):
        p._prompt_keys(None, kiro="skip", retry="ns onboard")
    assert len(calls) == p.TOKEN_TRIES


def test_a_bad_env_token_is_not_retried(monkeypatch):
    monkeypatch.setenv("KR_GITHUB_TOKEN", "bad")
    monkeypatch.setattr(p, "check_github_token", lambda t, retry="": (_ for _ in ()).throw(
        KrError("GitHub rejected that token")))
    with pytest.raises(KrError):
        p._prompt_keys(None, kiro="skip")


def test_a_bad_budget_is_asked_again(monkeypatch, capsys):
    answers = iter(["lots", "-5", "20", "not-an-email", "a@b.co"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(p.sys.stdin, "isatty", lambda: True, raising=False)
    result = p._ask_budget({}, None)
    assert result["MonthlyBudgetUsd"] == "20" and result["BudgetAlertEmail"] == "a@b.co"


def test_budget_email_defaults_from_git_when_a_budget_is_given(world):
    world["_git_config"].side_effect = lambda key: "dev@example.com" if key == "user.email" else None
    p.cmd_onboard(None, None, "kr", None, None, None, False, monthly_budget=30)
    assert world["deploy_stack"].call_args.args[3]["BudgetAlertEmail"] == "dev@example.com"


def test_keys_are_stored_after_the_deploy_and_the_profile_used_is_saved(world, monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "from-env")
    assert p.cmd_onboard("flag-profile", None, "kr", None, None, None, False) == 0
    assert world["order"] == ["deploy", "store"]
    assert Config.load().profile == "from-env"
    out = _all(capsys)
    assert "1. cd" in out and "2. ns run" in out and "3. ns status" in out


def test_a_failed_deploy_stores_no_keys(world):
    world["deploy_stack"].side_effect = KrError("boom")
    with pytest.raises(KrError):
        p.cmd_onboard(None, None, "kr", None, None, None, False)
    world["store_keys"].assert_not_called()


def test_the_plan_is_printed_and_a_no_cancels_before_any_key_is_asked(world, monkeypatch, capsys):
    monkeypatch.setattr(p.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert p.cmd_onboard(None, None, "kr", None, None, None, False, monthly_budget=0) == 1
    out = _all(capsys)
    assert "123456789012" in out and "ca-central-1" in out and "jane-doe" in out and "claude" in out
    world["_prompt_keys"].assert_not_called()
    world["deploy_stack"].assert_not_called()


def test_yes_skips_the_question(world, monkeypatch):
    monkeypatch.setattr(p.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    assert p.cmd_onboard(None, None, "kr", None, None, None, False, yes=True, monthly_budget=0) == 0


def test_the_sns_reminder_follows_a_new_budget(world, capsys):
    p.cmd_onboard(None, None, "kr", None, None, None, False, monthly_budget=10, budget_email="a@b.co")
    assert "Confirm subscription" in _all(capsys)


def test_access_denied_names_the_role_and_who_to_ask(world):
    world["deploy_stack"].side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}},
                                                    "CreateStack")
    with pytest.raises(KrError) as caught:
        p.cmd_onboard(None, None, "kr", None, None, None, False)
    assert "assumed-role/r/jane.doe" in str(caught.value) and "Ask your AWS admin" in str(caught.value)


def test_profile_not_found_lists_the_profiles(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(aws, "_available_profiles", lambda: ["dev", "prod"])
    hint = aws.login_hint(ProfileNotFound(profile="nope"), "nope")
    assert "nope" in hint and "dev, prod" in hint


def test_login_hint_depends_on_the_profile_type(monkeypatch):
    from botocore.exceptions import NoCredentialsError

    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setattr(aws, "_profile_is_sso", lambda profile: False)
    assert "aws configure --profile k" in aws.login_hint(NoCredentialsError(), "k")
    monkeypatch.setattr(aws, "_profile_is_sso", lambda profile: True)
    assert "aws sso login --profile k" in aws.login_hint(NoCredentialsError(), "k")


def test_help_and_errors_say_ns(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["something-else"])
    assert cli._prog() == "ns"
    text = cli._parser().format_help()
    assert "ns exec" in text and "kr exec" not in text and "engine [claude|kiro]" in text
    assert "Kiro only" in text


def test_error_prefix_is_ns(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    assert cli.main(["whoami"]) == 2
    assert capsys.readouterr().err.startswith("ns: ")


def test_no_arguments_and_no_config_says_first_time(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    assert cli.main([]) == 0
    assert "First time? Run `ns onboard`." in _all(capsys)


def test_unexpected_error_points_at_the_issue_tracker(capsys, monkeypatch):
    monkeypatch.delenv("KR_DEBUG", raising=False)
    monkeypatch.setattr(cli, "_dispatch", lambda args: (_ for _ in ()).throw(RuntimeError("x")))
    assert cli.main(["whoami"]) == 2
    err = capsys.readouterr().err
    assert "ns: unexpected error" in err and "issue tracker" in err and "UBC-CIC" not in err
