"""The runtime role's Claude engine permissions, the image include list and the doctor lines."""
import re
from pathlib import Path

import pytest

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


def test_invoke_only_the_three_profiles():
    assert set(arns("ClaudeInvokeProfiles")) == {
        f"arn:${{AWS::Partition}}:bedrock:ca-central-1:${{AWS::AccountId}}:inference-profile/{p}" for p in PROFILES}
    assert "bedrock:InvokeModelWithResponseStream" in block("ClaudeInvokeProfiles")


@pytest.mark.parametrize("sid, model, regions, profile", [
    ("ClaudeInvokeSonnetModel", "claude-sonnet-5-5", ["ca-central-1", "us-east-1", "us-east-2", "us-west-2"], "us.anthropic.claude-sonnet-5-5"),
    ("ClaudeInvokeHaikuModel", "claude-haiku-5-5", ["ca-central-1", "us-east-1", "us-east-2", "us-west-2"], "us.anthropic.claude-haiku-5-5"),
    ("ClaudeInvokeOpusModel", "claude-opus-5-5", ["ca-central-1", "us-east-1", "us-east-2", "us-west-2"],
     "us.anthropic.claude-opus-5-5"),
])
def test_foundation_models_only_through_their_profile(sid, model, regions, profile):
    assert sorted(arns(sid)[:-1]) == sorted(
        f"arn:${{AWS::Partition}}:bedrock:{r}::foundation-model/anthropic.{model}" for r in regions)
    assert "InferenceProfileArn" in block(sid) and arns(sid)[-1].endswith(f":inference-profile/{profile}")


def test_get_profile_and_global_deny():
    assert len(arns("ClaudeGetProfiles")) == 3 and "bedrock:GetInferenceProfile" in block("ClaudeGetProfiles")
    deny = block("NoGlobalInferenceProfiles")
    assert "Effect: Deny" in deny and "bedrock:InvokeModel" in deny
    assert "arn:${AWS::Partition}:bedrock:*:*:inference-profile/global.*" in deny


def test_no_wildcard_bedrock_or_marketplace():
    assert "bedrock:*\"" not in TEXT and "aws-marketplace:" not in TEXT


def test_image_include_has_claude_folder():
    assert "claude" in provisioning._IMAGE_INCLUDE
