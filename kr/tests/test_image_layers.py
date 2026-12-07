"""Dockerfile layer and extraction changes (agent/imp-image)."""
import re
from pathlib import Path

DOCKERFILE = (Path(__file__).resolve().parents[2] / "kiro" / "Dockerfile").read_text(encoding="utf-8")


def test_node_tarball_skips_docs():
    step = re.search(r"tar -xJf .*?;", DOCKERFILE, re.DOTALL).group(0)
    for name in ("CHANGELOG.md", "README.md", "LICENSE"):
        assert f"--exclude='{name}'" in step


def test_no_consecutive_user_switches():
    users = [ln.strip() for ln in DOCKERFILE.splitlines() if ln.startswith("USER ")]
    assert users == ["USER agent", "USER root", "USER agent"]
    assert "USER agent\nRUN playwright-cli --version\nUSER root" not in DOCKERFILE


def test_playwright_check_runs_as_agent_before_root_steps():
    check = DOCKERFILE.index("RUN playwright-cli --version")
    assert DOCKERFILE.rindex("USER agent", 0, check) > DOCKERFILE.index("RUN useradd")
    assert "USER root" not in DOCKERFILE[DOCKERFILE.rindex("USER agent", 0, check):check]
