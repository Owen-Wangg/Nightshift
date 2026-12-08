"""tools/build_changelog.py assembles docs/changes fragments into docs/changelog.md."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("build_changelog", ROOT / "tools" / "build_changelog.py")
bc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bc)

HEAD = "# Changelog\n\nIntro.\n\n## Unreleased\n\n### Old\n- old\n"


def _repo(tmp_path, fragments):
    (tmp_path / "docs" / "changes").mkdir(parents=True)
    (tmp_path / "docs" / "changelog.md").write_text(HEAD, encoding="utf-8")
    (tmp_path / "docs" / "changes" / "README.md").write_text("# format\n", encoding="utf-8")
    for name, text in fragments.items():
        (tmp_path / "docs" / "changes" / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_builds_section_at_top_and_removes_fragments(tmp_path):
    root = _repo(tmp_path, {"b.md": "### B\n- b\n", "a.md": "### A\n- a\n"})
    assert bc.main(["--root", str(root), "--date", "2026-01-02"]) == 0
    text = (root / "docs" / "changelog.md").read_text(encoding="utf-8")
    assert text == "# Changelog\n\nIntro.\n\n## 2026-01-02\n\n### A\n- a\n\n### B\n- b\n\n## Unreleased\n\n### Old\n- old\n"
    names = sorted(p.name for p in (root / "docs" / "changes").iterdir())
    assert names == ["README.md"]


def test_no_fragments_changes_nothing(tmp_path):
    root = _repo(tmp_path, {})
    assert bc.main(["--root", str(root), "--date", "2026-01-02"]) == 0
    assert (root / "docs" / "changelog.md").read_text(encoding="utf-8") == HEAD


def test_bad_fragment_fails_and_keeps_everything(tmp_path, capsys):
    root = _repo(tmp_path, {"ok.md": "### Ok\n- x\n", "bad.md": "no heading\n"})
    assert bc.main(["--root", str(root), "--date", "2026-01-02"]) == 1
    assert "bad.md" in capsys.readouterr().err
    assert (root / "docs" / "changelog.md").read_text(encoding="utf-8") == HEAD
    assert (root / "docs" / "changes" / "ok.md").exists()


def test_rejects_top_level_headings_and_bad_date(tmp_path):
    root = _repo(tmp_path, {"x.md": "### X\n- a\n## Sneaky\n"})
    assert bc.main(["--root", str(root), "--date", "2026-01-02"]) == 1
    assert bc.main(["--root", str(root), "--date", "yesterday"]) == 1


def test_changelog_without_sections_gets_section_appended(tmp_path):
    root = _repo(tmp_path, {"a.md": "### A\n- a\r\n"})
    (root / "docs" / "changelog.md").write_text("# Changelog\n", encoding="utf-8")
    assert bc.main(["--root", str(root), "--date", "2026-01-02"]) == 0
    assert (root / "docs" / "changelog.md").read_text(encoding="utf-8") == "# Changelog\n\n## 2026-01-02\n\n### A\n- a\n"


def test_real_fragments_directory_is_well_formed():
    for p in bc.find_fragments(ROOT / "docs" / "changes"):
        bc.read_fragment(p)
