"""Image and steering text checks for kiro/Dockerfile and kiro/steering."""
from pathlib import Path

KIRO = Path(__file__).resolve().parents[2] / "kiro"
DOCKERFILE = (KIRO / "Dockerfile").read_text(encoding="utf-8")
AGENT = (KIRO / "steering" / "agent.md").read_text(encoding="utf-8")
TOOLS = (KIRO / "steering" / "agent-tools.md").read_text(encoding="utf-8")


def test_dockerfile_smoke_tests_the_tools_agents_use():
    for check in ("awscurl --help", "aws --version", "playwright-cli --version"):
        assert check in DOCKERFILE


def test_agent_md_does_not_point_at_a_project_md_the_image_lacks():
    assert "use the values in `project.md`" not in AGENT


def test_agent_md_explains_the_repo_quarantine():
    assert "sets aside" in AGENT and "`mcp.json`" in AGENT and "never override the Guard" in AGENT


def test_agent_tools_screenshot_and_cdk_diff_notes():
    assert "mkdir -p" in TOOLS and "not mounted" in TOOLS
    assert "can read the deployed stack" not in TOOLS and "not been verified" in TOOLS


def test_agent_md_names_only_placeholders_it_uses():
    assert "<repo>" not in AGENT and "<FORK_OWNER>" not in AGENT


def test_agent_md_global_install_ban_allows_project_local_installs():
    assert "NEVER install global packages (system-wide" in AGENT and "`uv sync`" in AGENT
