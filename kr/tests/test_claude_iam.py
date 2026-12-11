"""The runtime role's Claude engine permissions, the image include list and the doctor lines."""
import re
from pathlib import Path

from kiro_remote import doctor, provisioning

TEMPLATE = Path(doctor.__file__).parent / "templates" / "developer.yaml"
TEXT = TEMPLATE.read_text()


def block(sid: str) -> str:
    match = re.search(rf"- Sid: {sid}\n(.*?)(?=\n              - Sid: |\n              # |\n      Tags:)", TEXT, re.DOTALL)
    assert match, sid
    return match.group(1)


def arns(sid: str) -> list[str]:
    return re.findall(r'"(arn:\$\{AWS::Partition\}:bedrock:[^"]+)"', block(sid))


PROFILES = {"us.anthropic.claude-sonnet-5-5", "us.anthropic.claude-haiku-5-5", "us.anthropic.claude-opus-5-5"}


PFX = "arn:${AWS::Partition}:bedrock:${BedrockRegion}:${AWS::AccountId}:inference-profile/${BedrockProfilePrefix}.anthropic.claude-"
PROFILE_ARNS = {PFX + m for m in ("sonnet-5-5", "haiku-5-5", "opus-5-5")}


def test_invoke_only_the_three_profiles():
    assert set(arns("ClaudeInvokeProfiles")) == PROFILE_ARNS
    assert "bedrock:InvokeModelWithResponseStream" in block("ClaudeInvokeProfiles")


def test_foundation_models_wildcard_region_only_through_profiles():
    found = arns("ClaudeInvokeModels")
    models = {f"arn:${{AWS::Partition}}:bedrock:*::foundation-model/anthropic.claude-{m}-5-5" for m in ("sonnet", "haiku", "opus")}
    assert set(found[:3]) == models and not any(f.endswith("*") for f in found)
    assert set(found[3:]) == PROFILE_ARNS
    assert "InferenceProfileArn" in block("ClaudeInvokeModels")


def test_get_profile_and_global_deny():
    assert set(arns("ClaudeGetProfiles")) == PROFILE_ARNS and "bedrock:GetInferenceProfile" in block("ClaudeGetProfiles")
    deny = block("NoGlobalInferenceProfiles")
    assert "Effect: Deny" in deny and "bedrock:InvokeModel" in deny
    assert "arn:${AWS::Partition}:bedrock:*:*:inference-profile/global.*" in deny


def test_region_prefix_and_budget_parameters_reach_the_runtime():
    import yaml
    class L(yaml.SafeLoader): pass
    L.add_multi_constructor("!", lambda loader, suffix, node: None)
    doc = yaml.load(TEXT, Loader=L)
    params = doc["Parameters"]
    assert params["BedrockRegion"]["Default"] == "ca-central-1" and "AllowedPattern" in params["BedrockRegion"]
    assert params["BedrockProfilePrefix"]["Default"] == "us"
    assert params["BedrockProfilePrefix"]["AllowedValues"] == ["us", "eu", "apac", "ca"]
    assert params["JobMaxUsd"]["Default"] == 20 and params["JobMaxUsd"]["MinValue"] > 0
    assert "ca-central-1" not in TEXT.split("Resources:")[1]
    assert "organization SCP" not in TEXT
    for key in ("KR_BEDROCK_REGION", "KR_BEDROCK_PROFILE_PREFIX", "KR_CLAUDE_MAX_USD"):
        assert key in TEXT.split("EnvironmentVariables:")[1]


def test_alarm_defaults_and_bedrock_budget():
    import yaml
    class L(yaml.SafeLoader): pass
    L.add_multi_constructor("!", lambda loader, suffix, node: None)
    doc = yaml.load(TEXT, Loader=L)
    p, r = doc["Parameters"], doc["Resources"]
    assert p["ActivityAlarmHourlyGbHours"]["Default"] == 12 and p["ActivityAlarmGbHours"]["Default"] == 128
    hourly = r["RuntimeActivityHourlyAlarm"]["Properties"]
    assert hourly["ComparisonOperator"] == "GreaterThanOrEqualToThreshold" and hourly["TreatMissingData"] == "missing"
    assert r["RuntimeActivityAlarm"]["Properties"]["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
    assert r["BedrockBudget"]["Properties"]["Budget"]["CostFilters"]["Service"] == [
        "Amazon Bedrock", *(f"Claude {m} 5.5 (Amazon Bedrock Edition)" for m in ("Sonnet", "Haiku", "Opus"))]
    assert r["BedrockBudget"]["Condition"] == "BedrockBudgetOn"
    assert p["BedrockBudgetUsd"]["Default"] == 0 and "ACCOUNT-WIDE" in p["BedrockBudgetUsd"]["Description"]
    assert "BedrockBudgetUsd" in TEXT.split("BedrockBudget:\n")[1].split("CostAlertTopic")[0]


def test_no_wildcard_bedrock_or_marketplace():
    assert "bedrock:*\"" not in TEXT and "aws-marketplace:" not in TEXT


def test_image_include_has_claude_folder():
    assert "claude" in provisioning._IMAGE_INCLUDE
