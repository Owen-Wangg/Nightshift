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


def test_page_removes_the_token_from_the_address_bar_but_keeps_it():
    text = PAGE.read_text(encoding="utf-8")
    assert "history.replaceState" in text and "params.delete('token')" in text
    assert "sessionStorage.setItem('kr-office-token'" in text and "sessionStorage.getItem('kr-office-token')" in text


def test_page_polls_every_five_seconds_and_pauses_when_hidden():
    text = PAGE.read_text(encoding="utf-8")
    assert "JOBS_POLL_MS = 5000" in text and "setInterval(pollJobs, JOBS_POLL_MS)" in text
    assert "if (document.hidden) return;" in text and "visibilitychange" in text


def test_log_view_keeps_one_text_node_and_a_running_length():
    text = PAGE.read_text(encoding="utf-8")
    assert "appendData" in text and "logLen += text.length" in text
    assert "term.textContent.length" not in text and "term.appendChild(document.createTextNode(String(d.text)))" not in text


def test_page_accessibility_hooks():
    text = PAGE.read_text(encoding="utf-8")
    assert 'id="termInfo" role="status" aria-live="polite"' in text
    assert "setAttribute('role', 'list')" in text and "setAttribute('role', 'listitem')" in text
    assert "j.error" in text


def _luminance(color):
    channels = [int(color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_small_text_colours_have_4_5_to_1_contrast():
    text = PAGE.read_text(encoding="utf-8")
    note_bg = dict(re.findall(r"(\w+): '(#[0-9a-f]{6})'", re.search(r"const NOTE_BG = \{(.*?)\}", text).group(1)))
    note_fg = dict(re.findall(r"(\w+): '(#[0-9a-f]{6}|#fff)'", re.search(r"const NOTE_TEXT = \{(.*?)\}", text).group(1)))
    assert len(note_bg) == 6
    for role, bg in note_bg.items():
        fg = note_fg[role]
        fg = "#ffffff" if fg == "#fff" else fg
        assert _contrast(fg, bg) >= 4.5, role
    for fg, bg in (("#5c626c", "#f4f6f8"), ("#2a1a0c", "#b98a55"), ("#9d8fb0", "#231c29"), ("#b9acc7", "#2a2230"),
                   ("#ffffff", "#2f7f42"), ("#1a7f3c", "#f4f6f8")):
        assert _contrast(fg, bg) >= 4.5, (fg, bg)
    assert "color: #8a909a" not in text and "background: #3a8f4c" not in text
