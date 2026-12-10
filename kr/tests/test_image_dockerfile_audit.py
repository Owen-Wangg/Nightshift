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


def test_team_steering_is_converted_generically_and_checked():
    # No file name is hard-coded: "inclusion: always" stays, everything else becomes manual, and a
    # generic check afterwards fails the build for any steering file that is neither.
    assert "ubc-cic-" not in DOCKERFILE and "UBC CIC" not in DOCKERFILE
    assert "team-steerin[g]/" in DOCKERFILE  # optional: the build works when the folder is absent
    convert = re.search(r"^RUN set -eu; \\\n    dest=.*?chown -R agent:agent \"\$dest\"$", DOCKERFILE,
                        re.DOTALL | re.MULTILINE)
    assert convert, "missing team steering conversion step"
    assert 'if [ "$inc" = always ]' in convert.group(0) and "inclusion: manual" in convert.group(0)
    check = re.search(r"^RUN ! grep -L .*\| grep \.$", DOCKERFILE, re.MULTILINE)
    assert check, "missing post-conversion verification"
    assert "inclusion: (always|manual)" in check.group(0)
