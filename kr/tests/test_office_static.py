"""Static checks for the kr office page (office_static/index.html)."""

import re
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "src" / "kiro_remote" / "office_static" / "index.html"


def test_page_exists():
    assert PAGE.is_file()


def test_page_has_no_external_urls():
    assert not re.search(r"https?://", PAGE.read_text(encoding="utf-8"))


def test_page_never_assigns_to_inner_html():
    text = PAGE.read_text(encoding="utf-8")
    assert not re.search(r"innerHTML\s*(\+?=|\))", text)
    assert "innerHTML" not in text and "insertAdjacentHTML" not in text


def test_page_sends_token_header():
    assert "X-Kr-Token" in PAGE.read_text(encoding="utf-8")


def test_page_has_boards_and_vacant_signs():
    text = PAGE.read_text(encoding="utf-8")
    for needle in ("vacant", "kr run --role ceo", "kr run --role board", "In progress", "Blocked", "Done", "Failed",
                   "role_source", "inferred", "links", "branch"):
        assert needle in text


def test_page_validates_github_links_by_parsing():
    text = PAGE.read_text(encoding="utf-8")
    assert "new URL(" in text and "protocol !== 'https:'" in text and "'github.com'" in text
    assert "noopener noreferrer" in text
