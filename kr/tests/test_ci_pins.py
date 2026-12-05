"""CI pins: the scanner images in ci.yml must match ci/Dockerfile.scanners (which Dependabot updates)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = re.compile(r"ghcr\.io/[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}")


def test_workflow_images_match_the_dependabot_dockerfile():
    workflow = set(IMAGE.findall((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")))
    dockerfile = set(IMAGE.findall((ROOT / "ci/Dockerfile.scanners").read_text(encoding="utf-8")))
    assert workflow and workflow == dockerfile


def test_dependabot_watches_the_ci_project_and_images():
    text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
    assert len(re.findall(r"directory: /ci\b", text)) == 2


def test_ci_tools_are_pinned_exactly():
    text = (ROOT / "ci/pyproject.toml").read_text(encoding="utf-8")
    deps = re.search(r"dependencies = \[(.*?)\]", text, re.DOTALL)
    pins = re.findall(r'"([^"]+)"', deps.group(1))
    assert pins and all("==" in pin for pin in pins)


def test_workflow_no_longer_uses_unpinned_uvx_scanners():
    assert "uvx" not in (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
