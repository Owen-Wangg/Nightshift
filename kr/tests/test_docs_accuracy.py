"""Guard rules and changelog statements in the docs must match the code."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECURITY = (ROOT / "docs" / "security-guide.md").read_text(encoding="utf-8")
CHANGELOG = (ROOT / "docs" / "changelog.md").read_text(encoding="utf-8")


def test_guard_rule_list_is_complete():
    assert "A fifth rule" not in SECURITY
    guard = SECURITY.split("## Residual risk", 1)[0]
    for item in ("/etc/gitconfig", "git-credential-tokenvault", "aws secretsmanager", "`.kiro/settings`"):
        assert item in guard, item


def test_residual_risk_does_not_contradict_guard():
    risk = SECURITY.split("## Residual risk", 1)[1]
    assert "can do the same, for example `git credential fill`" not in risk


def test_changelog_job_timeout_is_not_stale():
    code = (ROOT / "kiro" / "kr-remote").read_text(encoding="utf-8")
    assert '"KR_JOB_TIMEOUT"' in code
    assert "does not read it from the runtime environment" not in CHANGELOG
