from pathlib import Path

TEXT = (Path(__file__).resolve().parents[2] / "kiro/steering/agent.md").read_text(encoding="utf-8")


def test_git_and_guard_headings_kept():
    for h in ("## Git Workflow (fork-based)", "## Guard layer", "## Restrictions"):
        assert h in TEXT
    assert "NEVER push to `main`, `master` or `develop`" in TEXT
    assert "Never force push" in TEXT


def test_speed_rules_present():
    assert "only when the change touches `kr/src` or `kiro/`" in TEXT
    assert "only the test files you touched or added" in TEXT
    assert "`kr ship` and CI run the full 3.10 suite" in TEXT
    assert "docs-only tasks run no tests, lint or build" in TEXT
    assert "Batch several file reads into one command" in TEXT
    assert "Never wait with `sleep N`" in TEXT
    assert "do not rerun the whole suite" in TEXT


def test_blank_line_before_python_projects():
    t = (Path(__file__).resolve().parents[2] / "kiro/steering/agent-tools.md").read_text(encoding="utf-8")
    assert "\n\n## Python Projects" in t
