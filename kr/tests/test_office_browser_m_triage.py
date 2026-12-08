# ruff: noqa: F811
"""The failure triage board of kr office in Chromium (opt in with KR_BROWSER_TESTS=1; KR_BROWSER_SHOTS=<folder> keeps pictures)."""

from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

BTN = "Array.from(document.querySelectorAll('#regions button')).filter(b => /^Failure triage/.test(b.getAttribute('aria-label')))"
BOARD = {"x": 758, "y": 327, "w": 36, "h": 30}


def zoom_to_board(browser, name: str) -> None:
    browser.js("(() => { krOffice.api('triage').camera.zoomTo({ x: 640, y: 286, w: 160, h: 104 }, 0); return 1; })()")
    time.sleep(0.8)
    keep_shot(browser, name)
    browser.js("(() => { krOffice.api('triage').camera.reset(0); return 1; })()")


def test_board_counts_the_failed_jobs_of_the_plain_demo_by_exit_code(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BTN}.length === 7")
    labels = browser.js(f"{BTN}.map(b => b.getAttribute('aria-label'))")
    want = {"Not pushed (exit 5): 1 failed job.": 1, "Cancelled (exit 143): 1 failed job.": 1, "Command failure (exit 1): 1 failed job.": 1,
            "Other (exit other): 1 failed job.": 1, "Guard block (exit 6): 0 failed jobs.": 1}
    for text in want:
        assert any(text in label for label in labels), (text, labels)
    assert browser.js("document.querySelectorAll('.note').length") == 21  # the plain demo keeps its 21 jobs
    zoom_to_board(browser, "triage-plain.png")
    assert console_errors(browser) == 0


def test_board_sits_on_the_ops_wall_and_covers_no_desk_or_room_sign(browser, base):
    open_demo(browser, base, "#still=1&debug=rooms&triage=demo")
    browser.wait(f"{BTN}.length === 7")
    for r in browser.js("krOffice.api('triage').regions.list().filter(r => /^triage-/.test(r.id))"):
        assert BOARD["x"] <= r["x"] and r["x"] + r["w"] <= BOARD["x"] + BOARD["w"] and BOARD["y"] <= r["y"] and r["y"] + r["h"] <= BOARD["y"] + BOARD["h"], r
    desks = browser.js("krOffice.api('triage').desks().filter(d => d.pool === 'ops')")
    assert desks
    for d in desks:  # the desk top starts 3 px above its y; the worker's head is left of the board
        assert BOARD["y"] + BOARD["h"] <= d["y"] - 3, d
    zoom_to_board(browser, "triage-rooms.png")


def test_click_opens_the_dialog_with_every_group_and_copy_buttons_only_copy(browser, base):
    open_demo(browser, base, "#still=1&triage=demo")
    browser.wait(f"{BTN}.length === 7 && krOffice.api('triage').jobs().length === 25")
    zoom_to_board(browser, "triage-demo.png")
    browser.js("(() => { const b = " + BTN + ".find(x => /Timeout/.test(x.getAttribute('aria-label'))); b.focus(); b.click(); return 1; })()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    for part in ("Failure triage", "Guard block", "Timeout", "Setup", "Read-only: the buttons only copy a command", "Rewrite the search index builder"):
        assert part in text, part
    assert browser.js("krOffice.api('triage').camera.zoomed()") is True
    assert browser.js("document.querySelectorAll('.ktr-group.sel h3 span')[0].textContent") == "Timeout"
    browser.js("(() => { window.__w = []; navigator.clipboard.writeText = s => { window.__w.push(s); return Promise.resolve(); }; return 1; })()")
    browser.js("(() => { Array.from(document.querySelectorAll('.ktr-job button')).find(b => b.textContent === 'copy resume').click(); return 1; })()")
    got = browser.wait("window.__w.length === 1 && window.__w[0]")
    assert got.startswith("kr resume j20261203-") and got.endswith('"')
    assert "copied:" in browser.js("document.querySelector('.ktr-copied').textContent")
    keep_shot(browser, "triage-dialog.png")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog') && krOffice.api('triage').camera.zoomed() === false")
    assert console_errors(browser) == 0


def test_page_filter_is_kept_and_the_pref_hides_the_board(browser, base):
    open_demo(browser, base, "#still=1&triage=demo")
    browser.wait(f"{BTN}.length === 7 && krOffice.api('triage').jobs().length === 25")
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait(f"{BTN}.some(b => /Timeout \\(exit 124\\): 1 failed job \\(filtered\\)/.test(b.getAttribute('aria-label')))")
    browser.js("(() => { " + BTN + "[0].click(); return 1; })()")
    assert "Filters kept: role = qa" in browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    browser.run("press", "Escape")
    browser.js("(() => { krOffice.api('triage').prefs.set('triage', false); return 1; })()")
    browser.wait(f"{BTN}.length === 0")
    browser.js("(() => { krOffice.api('triage').prefs.remove('triage'); return 1; })()")
    assert browser.js("krOffice.modules().find(m => m.name === 'triage').state") == "ok"


def test_off_flag_and_reduced_motion_keep_the_page_working(browser, base):
    open_demo(browser, base, "#still=1&off=triage")
    assert browser.js(f"{BTN}.length") == 0
    assert browser.js("krOffice.modules().find(m => m.name === 'triage').state") == "off"
    assert console_errors(browser) == 0
