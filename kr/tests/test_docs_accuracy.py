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


def test_job_timeout_docs_match_template():
    template = (ROOT / "kr" / "src" / "kiro_remote" / "templates" / "developer.yaml").read_text(encoding="utf-8")
    assert "Default: 27000" in template
    for name in ("user-guide", "security-guide", "troubleshooting", "deployment-guide"):
        text = (ROOT / "docs" / f"{name}.md").read_text(encoding="utf-8")
        assert "stops after 8 hours" not in text and "8-hour limit" not in text, name
        assert "not yet settable" not in text, name


def test_deployment_guide_update_stack_lists_every_parameter():
    template = (ROOT / "kr" / "src" / "kiro_remote" / "templates" / "developer.yaml").read_text(encoding="utf-8")
    params = template.split("Parameters:", 1)[1].split("\nConditions:", 1)[0]
    names = [ln.strip()[:-1] for ln in params.splitlines() if ln.startswith("  ") and not ln.startswith("   ") and ln.strip().endswith(":")]
    guide = (ROOT / "docs" / "deployment-guide.md").read_text(encoding="utf-8")
    command = guide.split("aws cloudformation update-stack", 1)[1].split("```", 1)[0]
    for name in names:
        assert f"ParameterKey={name}," in command, name
