"""The Mermaid architecture diagram only names resources that exist in the CloudFormation templates."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TEMPLATES = REPO / "ns" / "src" / "nightshift" / "templates"
MMD = REPO / "docs" / "media" / "architecture.mmd"
DOC = REPO / "docs" / "architecture-deep-dive.md"
CFN = re.compile(r"^\s*%%\s*cfn:\s*(\w+\.yaml):(\w+):([\w:]+)\s*$", re.MULTILINE)


def _resources(template: str) -> dict[str, str]:
    """Logical id -> Type, read from the text so the CloudFormation tags need no loader."""
    found, in_resources, current = {}, False, None
    for line in (TEMPLATES / template).read_text(encoding="utf-8").splitlines():
        if re.match(r"^\w", line):
            in_resources = line.startswith("Resources:")
            continue
        if not in_resources:
            continue
        head = re.match(r"^  (\w+):\s*$", line)
        if head:
            current = head.group(1)
            continue
        kind = re.match(r"^    Type:\s*([\w:]+)\s*$", line)
        if kind and current:
            found[current] = kind.group(1)
    return found


def test_every_cfn_annotation_matches_a_template_resource():
    refs = CFN.findall(MMD.read_text(encoding="utf-8"))
    assert len(refs) >= 15  # the diagram is annotated, not decorative
    cache = {}
    for template, logical_id, kind in refs:
        assert template in ("base.yaml", "developer.yaml"), template
        res = cache.setdefault(template, _resources(template))
        assert res.get(logical_id) == kind, f"{template}:{logical_id} is {res.get(logical_id)!r}, the diagram says {kind}"


def test_diagram_covers_both_templates_and_the_mermaid_header():
    text = MMD.read_text(encoding="utf-8")
    assert text.startswith("flowchart")
    templates = {t for t, _, _ in CFN.findall(text)}
    assert templates == {"base.yaml", "developer.yaml"}


def test_doc_embeds_the_diagram_source_unchanged():
    """The mermaid block in the deep dive is the file, so the doc cannot drift from the tested diagram."""
    doc = DOC.read_text(encoding="utf-8")
    match = re.search(r"```mermaid\n(.*?)```", doc, re.DOTALL)
    assert match, "docs/architecture-deep-dive.md has no mermaid block"
    assert match.group(1).strip() == MMD.read_text(encoding="utf-8").strip()


def test_token_vault_is_not_claimed_as_a_template_resource():
    """Keys are stored by ns onboard through the AgentCore API; the templates have no secret resource."""
    for template in ("base.yaml", "developer.yaml"):
        assert not any("SecretsManager" in kind for kind in _resources(template).values())
    assert "not CloudFormation" in MMD.read_text(encoding="utf-8")
