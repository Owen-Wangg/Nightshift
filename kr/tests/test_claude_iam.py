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


def test_claude_lines_ok():
    out = []
    doctor._report_claude(["claude-version: 2.1.0 (Claude Code)", "claude-access: ok ACTIVE"],
                          lambda level, what, fix=None: out.append((level, what)))
    assert out[0] == ("ok", "Claude Code: 2.1.0 (Claude Code)")
    assert out[1][0] == "ok" and "us.anthropic.claude-sonnet-5-5" in out[1][1]


def test_claude_access_denied_is_a_warning():
    out = []
    doctor._report_claude(["claude-access: fail AccessDenied"], lambda level, what, fix=None: out.append((level, what)))
    assert out == [("warn", "Claude engine access: AccessDenied")]


class _Remote:
    def __init__(self, result):
        self.result = result

    def run(self, command):
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def test_probe_parses_and_stays_silent_when_absent():
    got = doctor._probe_claude(_Remote((0, "claude-version: 2.1\nclaude-access: ok ACTIVE\n")))
    assert got == ["claude-version: 2.1", "claude-access: ok ACTIVE"]
    assert doctor._probe_claude(_Remote((0, ""))) == []
    assert doctor._probe_claude(_Remote(RuntimeError("x"))) == []
    assert doctor._probe_claude(object()) == []
