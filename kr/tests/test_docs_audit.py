"""Docs claims that were wrong and are now pinned to the code."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def _row(text: str, parameter: str) -> list[str]:
    line = next(item for item in text.splitlines() if item.startswith(f"| `{parameter}`"))
    return [cell.strip() for cell in line.strip("|").split("|")]


def test_parameters_kept_by_onboard_and_upgrade_are_documented_as_kept() -> None:
    from kiro_remote import provisioning

    source = Path(provisioning.__file__).read_text(encoding="utf-8")
    assert '"MaxLifetimeSeconds": None' in source and '"JobTimeoutSeconds": None' in source
    text = _read("deployment-guide.md")
    for parameter in ("MaxLifetimeSeconds", "ActivityAlarmGbHours", "ActivityAlarmHourlyGbHours", "JobTimeoutSeconds"):
        cells = _row(text, parameter)
        assert cells[-2:] == ["Kept", "Kept"], (parameter, cells)
    assert "resets the maximum lifetime" not in text
    assert "may reset" not in text


def test_build_image_documents_allow_dirty_and_source() -> None:
    from kiro_remote.cli import _parser

    admin = _parser().commands["admin"]
    build = admin._subparsers._group_actions[0].choices["build-image"]
    text = _read("deployment-guide.md")
    for flag in ("--allow-dirty", "--source"):
        assert flag in build._option_string_actions and flag in text


def test_exit_code_4_lists_the_github_token_check() -> None:
    run_sh = (ROOT / "kiro" / "run.sh").read_text(encoding="utf-8")
    assert re.search(r"GitHub rejected the token.*\n\s*exit 4", run_sh)
    text = _read("troubleshooting.md")
    assert "GitHub token" in next(line for line in text.splitlines() if line.startswith("| 4 |"))
    assert "Three causes" in text


def test_readme_lists_every_client_module() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    line = next(item for item in readme.splitlines() if "src/kiro_remote/" in item)
    for module in (ROOT / "kr" / "src" / "kiro_remote").glob("*.py"):
        if module.stem != "__init__":
            assert module.stem in line, module.stem
