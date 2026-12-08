# ruff: noqa: F811
"""The wall room of kr office in Chromium: clock, calendar and job banner (opt in with KR_BROWSER_TESTS=1)."""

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

BUTTONS = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => /^(Wall clock|Wall calendar|Job banner)/.test(l))"


def test_wall_draws_in_its_room_and_the_still_clock_reads_ten_oh_eight(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BUTTONS}.length === 3")
    labels = browser.js(BUTTONS)
    assert any(label.startswith("Wall clock: 10:08") for label in labels)
    assert any("Tuesday 8 December 2026" in label for label in labels)
    assert any("loaded jobs only" in label for label in labels)
    browser.js("(() => { krOffice.api('wall').camera.zoomTo({ x: 294, y: 2, w: 212, h: 36 }, 0); return 1; })()")
    time.sleep(0.8)
    keep_shot(browser, "wall-still.png")
    browser.js("(() => { krOffice.api('wall').camera.reset(0); return 1; })()")
    regions = browser.js("krOffice.api('wall').regions.list()")
    for r in regions:
        assert 294 <= r["x"] and 2 <= r["y"] and r["x"] + r["w"] <= 506 and r["y"] + r["h"] <= 38, r  # on the back wall, over the middle of the office
    assert console_errors(browser) == 0


def test_click_zooms_in_opens_the_panel_with_the_loaded_only_note_and_escape_returns(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BUTTONS}.length === 3")
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Job banner')); b.focus(); b.click(); return 1; })()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    assert "10:08" in text and "Running now" in text and "Failed today" in text and "loaded in this window only" in text
    assert browser.js("krOffice.api('wall').camera.zoomed()") is True
    keep_shot(browser, "wall-panel.png")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog') && krOffice.api('wall').camera.zoomed() === false")


def test_pref_hides_the_wall_and_the_toggle_brings_it_back(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BUTTONS}.length === 3")
    browser.js("(() => { krOffice.api('wall').prefs.set('wall', false); return 1; })()")
    browser.wait(f"{BUTTONS}.length === 0")
    keep_shot(browser, "wall-hidden.png")
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => b.getAttribute('aria-label').startsWith('Show the wall clock')).click(); return 1; })()")
    browser.wait(f"{BUTTONS}.length === 3")
    browser.js("(() => { krOffice.api('wall').prefs.remove('wall'); return 1; })()")
    assert browser.js("krOffice.modules().find(m => m.name === 'wall').state") == "ok"
    assert console_errors(browser) == 0
