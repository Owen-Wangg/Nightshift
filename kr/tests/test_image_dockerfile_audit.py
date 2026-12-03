"""Regression tests for kiro/Dockerfile build-time checks."""
import re
from pathlib import Path

DOCKERFILE = (Path(__file__).resolve().parents[2] / "kiro" / "Dockerfile").read_text(encoding="utf-8")


def test_git_identity_build_args_are_not_spliced_into_a_quoted_su_command():
    # A name such as O'Brien would close the single quote inside `su -c '...'` and break the build.
    assert "su - agent" not in DOCKERFILE
    assert "chown agent:agent /home/agent/.gitconfig" in DOCKERFILE


def test_build_fails_early_on_non_arm64_hosts():
    arch_check = DOCKERFILE.index('test "$(uname -m)" = aarch64')
    assert arch_check < DOCKERFILE.index("RUN dnf install")


def test_org_steering_that_stays_always_on_is_limited_to_the_two_named_files():
    # After the sed demotes ubc-cic-*.md to manual, the build must verify none was left on "auto".
    block = re.search(r"^RUN ! find .*?\| grep \.$", DOCKERFILE, re.DOTALL | re.MULTILINE)
    assert block, "missing post-sed verification"
    assert "grep -L '^inclusion: manual'" in block.group(0)
