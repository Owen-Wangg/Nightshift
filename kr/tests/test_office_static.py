"""Static checks for the kr office page (office_static/index.html)."""

import itertools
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
    assert "sessionStorage" not in text and 'name="kr-token" content="__KR_TOKEN__"' in text
    assert '<script nonce="__KR_NONCE__">' in text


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


def test_desk_overlay_fits_inside_the_row_pitch():
    text = PAGE.read_text(encoding="utf-8")
    rows = [int(n) for n in re.search(r"const DESK_ROWS = \[([\d, ]+)\]", text).group(1).split(",")]
    band = re.search(r"DESK_OVERLAY = \{ top: (\d+), bottom: (\d+) \}", text)
    top, bottom = int(band.group(1)), int(band.group(2))
    pitch = min(b - a for a, b in itertools.pairwise(rows))
    assert pitch >= 45 and bottom - top < pitch  # the next row's overlay band starts below this one's end
    # label starts at slot y + 13 and is 8 high; icons sit beside it, centred on it
    assert top <= 13 - 3 and 13 + 8 + 3 <= bottom
    assert "const sideBySide" in text and "drawIndicators(c, t, Math.ceil(w / 2) + 9, base + 4)" in text
    # horizontally: icons (up to 22 px) right of the label, interns (3 x 9 px plus "+N") left of it
    xs = [int(n) for n in re.search(r"DESK_ROWS\.slice\(0, 3\)\.forEach\(y => \[([\d, ]+)\]", text).group(1).split(",")]
    gap = min(b - a for a, b in itertools.pairwise(xs))
    half = (0.6 * 5.5 * len("9 abcd?") + 6) / 2  # widest label: index, 4-digit short id, "?"
    right = half + int(re.search(r"Math\.ceil\(w / 2\) \+ (\d+), base \+ 4", text).group(1)) + 22
    left = half + int(re.search(r"x - Math\.ceil\(w / 2\) - (\d+) : x - 9", text).group(1)) + 4
    assert right + left < gap


def test_banner_is_only_rewritten_when_the_text_changes():
    text = PAGE.read_text(encoding="utf-8")
    assert "if (b.textContent !== msg) b.textContent = msg;" in text
    assert "b.textContent = 'API error: '" not in text


def test_log_poll_has_an_in_flight_guard():
    text = PAGE.read_text(encoding="utf-8")
    assert "if (logBusy === gen) return;" in text and "logBusy = gen;" in text
    assert text.count("if (logBusy === gen) logBusy = null;") == 2


def test_boards_restore_keyboard_focus_after_a_rebuild():
    text = PAGE.read_text(encoding="utf-8")
    assert "dataset.focusKey = 'note:' + j.id" in text and "dataset.focusKey = 'pin:' + j.id" in text
    assert "again.focus({ preventScroll: true })" in text


def test_csp_stays_strict_and_text_is_never_html():
    from kiro_remote import office
    assert "default-src 'none'" in office.CSP and "connect-src 'self'" in office.CSP
    assert "unsafe-eval" not in office.CSP and "script-src {script}" in office.CSP and "script-src 'unsafe-inline'" not in office.CSP
    text = PAGE.read_text(encoding="utf-8")
    assert not re.search(r"\b(?:outerHTML|document\.write|eval\(|new Function)", text)


def test_page_handles_vanished_jobs_overlapping_polls_and_failed_copy():
    text = PAGE.read_text(encoding="utf-8")
    assert "if (selected && !jobsById.has(selected)) closePanel();" in text
    assert "if (jobsBusy) return;" in text and "AbortSignal.timeout(" in text
    assert "if (c.leaving && job.state !== 'finished')" in text
    assert "ok = document.execCommand('copy');" in text and "if (!selected && !logFor) return;" in text


def test_page_counts_all_jobs_reports_hidden_ones_and_never_clips():
    text = PAGE.read_text(encoding="utf-8")
    assert "jobsById.forEach(j => { counts[normRole(j.role)]++; });" in text and "not shown (no free desk)" in text
    assert "Math.max(DPR, Math.min(availW" in text and "overflow: auto" in text and "margin: auto" in text
    assert "position: absolute; inset: 0; z-index: 5;" in text and "inset: 40px" not in text


def test_page_manages_focus_and_labels_and_keeps_copy_status_separate():
    text = PAGE.read_text(encoding="utf-8")
    assert 'id="pTitle" tabindex="-1"' in text and "$('pTitle').focus(" in text and "back.focus(" in text
    assert 'role="log" aria-label="Job log"' in text and "Press 1 to 9" in text
    assert 'id="copyInfo" role="status"' in text and "$('copyInfo').textContent = 'copied: '" in text
    assert "$('termInfo').textContent = 'copied" not in text


def test_page_skips_unchanged_board_rebuilds_and_marks_demo():
    text = PAGE.read_text(encoding="utf-8")
    assert "if (key === boardsKey) return;" in text and "chipText[r]" in text
    assert "kr office (DEMO data)" in text
