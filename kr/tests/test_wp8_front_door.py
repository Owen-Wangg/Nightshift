"""The front-door docs install from the owner's repository and state facts only."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALL_DOCS = ["README.md", "docs/user-guide.md", "docs/getting-started.md"]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_install_lines_point_at_the_owner_repository():
    for path in INSTALL_DOCS:
        text = _read(path)
        assert "github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr" in text, path
        assert "github.com/UBC-CIC" not in text, path
    assert "repository is private" not in _read("docs/user-guide.md")


def test_readme_names_the_author_and_the_origin_without_inventing_numbers():
    readme = _read("README.md")
    credits = readme.split("## Credits", 1)[1].split("## License", 1)[0]
    assert "Owen Wang" in credits and "UBC Cloud Innovation Centre" in credits
    for claim in ("stars", "downloads", "users", "hours saved", "speed-up of"):
        assert claim not in readme.split("### Facts about the repository", 1)[1].split("### Security controls", 1)[0].replace(
            "Not measured, so not claimed: cost per job, speed-up, number of users.", ""
        )


def test_readme_has_no_ci_badge_until_the_owner_confirms_a_green_run():
    assert "actions/workflows/ci.yml/badge" not in _read("README.md")


def test_naming_note_and_eval_row_exist():
    assert "## Names" in _read("CONTRIBUTING.md")
    for path in ("README.md", "docs/user-guide.md"):
        assert "ns eval run" in _read(path), path
