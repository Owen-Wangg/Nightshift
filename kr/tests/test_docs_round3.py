"""Doc claims that must match the templates and code (round 3 doc audit)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _doc(name: str) -> str:
    return (ROOT / "docs" / name).read_text(encoding="utf-8")


def _template_parameters() -> list[str]:
    text = (ROOT / "kr" / "src" / "kiro_remote" / "templates" / "developer.yaml").read_text(encoding="utf-8")
    block = text.split("\nParameters:\n", 1)[1]
    block = re.split(r"^\S", block, maxsplit=1, flags=re.MULTILINE)[0]
    return re.findall(r"^  ([A-Za-z]+):\s*$", block, re.MULTILINE)


def test_deployment_guide_parameter_table_lists_every_stack_parameter() -> None:
    guide = _doc("deployment-guide.md")
    table = guide.split("### Developer stack parameters", 1)[1].split("\n### ", 1)[0]
    params = _template_parameters()
    assert "JobTimeoutSeconds" in params and len(params) >= 15
    for name in params:
        assert f"`{name}`" in table, name


def test_deployment_guide_ssm_parameter_uses_the_prefix() -> None:
    guide = _doc("deployment-guide.md")
    assert "/<prefix>/agent-image-uri" in guide.split("`build-image` packages", 1)[1].split("\n", 1)[0]


def test_architecture_guide_gives_the_job_limit_not_a_flat_8_hours() -> None:
    text = _doc("architecture-deep-dive.md")
    assert "a job is stopped after 8 hours" not in text
    assert "JobTimeoutSeconds" in text


def test_modification_guide_says_project_md_is_not_in_the_image() -> None:
    text = _doc("modification-guide.md")
    assert "every file in `kiro/steering/` is copied into the image" not in text
    assert "not** copied into the image" in text


def test_security_guide_documents_the_hourly_alarm_and_budget_gap() -> None:
    text = _doc("security-guide.md")
    section = text.split("## Cost guardrails", 1)[1].split("\n## ", 1)[0]
    assert "RuntimeActivityHourlyAlarm" in section and "ActivityAlarmHourlyGbHours" in section
    assert "NAT gateway" in section
    assert "35 days" in text


def test_troubleshooting_documents_kr_debug() -> None:
    assert "KR_DEBUG" in _doc("troubleshooting.md")
    assert "KR_DEBUG" in (ROOT / "kr" / "src" / "kiro_remote" / "cli.py").read_text(encoding="utf-8")
