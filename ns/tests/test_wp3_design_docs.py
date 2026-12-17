"""docs/design.md and the two index pages cite only paths that exist and list every file."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "docs" / "design.md"
INDEX = ROOT / "docs" / "README.md"
RESEARCH = ROOT / "docs" / "research" / "README.md"


def _strip_fences(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def test_design_backticked_paths_exist() -> None:
    text = _strip_fences(DESIGN.read_text(encoding="utf-8"))
    missing = []
    for span in re.findall(r"`([^`\n]+)`", text):
        if re.fullmatch(r"(?:ns|kiro|docs|tools)/[\w./-]+\.(?:py|sh|md|json|yaml|toml)", span) and not (ROOT / span).exists():
            missing.append(span)
    assert not missing, f"design.md cites paths that do not exist: {missing}"


def test_design_has_required_sections() -> None:
    text = DESIGN.read_text(encoding="utf-8")
    for heading in ("Threat model", "fail-closed", "one microVM per developer", "deterministic merge", "Cost controls", "Limits and non-goals", "Alternatives"):
        assert heading.lower() in text.lower(), heading
    assert "no hard monthly cap" in text.lower()
    assert "compare-alternatives.md" in text


def test_research_index_lists_every_research_file() -> None:
    listed = set(re.findall(r"\]\(([\w-]+\.md)\)", RESEARCH.read_text(encoding="utf-8")))
    actual = {p.name for p in (ROOT / "docs" / "research").glob("*.md")} - {"README.md"}
    assert listed == actual


def test_docs_index_lists_every_docs_page() -> None:
    listed = set(re.findall(r"\]\(([\w-]+\.md)\)", INDEX.read_text(encoding="utf-8")))
    actual = {p.name for p in (ROOT / "docs").glob("*.md")} - {"README.md"}
    assert listed == actual
