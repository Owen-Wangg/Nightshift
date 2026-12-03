# ruff: noqa: F811
"""The phone layout of kr office in a narrow Chromium window (opt in with KR_BROWSER_TESTS=1)."""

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

ROWS = "document.querySelectorAll('#phoneList .ph-row').length"
LIST_SHOWN = "getComputedStyle(document.getElementById('phoneList')).display !== 'none'"
STAGE_SHOWN = "getComputedStyle(document.getElementById('stage')).display !== 'none'"


def narrow(browser, w=390, h=800):
    browser.run("resize", str(w), str(h))
    time.sleep(0.5)


def test_narrow_window_shows_the_list_with_collapsed_filters_and_a_tap_opens_the_panel(browser, base):
    open_demo(browser, base, "#still=1")
    assert browser.js(LIST_SHOWN) is False and browser.js(STAGE_SHOWN) is True  # wide: the office as before
    narrow(browser)
    browser.wait(f"{ROWS} >= 10")
    assert browser.js(LIST_SHOWN) is True and browser.js(STAGE_SHOWN) is False
    assert browser.js("getComputedStyle(document.getElementById('fText')).display") == "none"  # filters collapsed
    first = browser.js("(() => { const r = document.querySelector('#phoneList .ph-row'); return r.textContent; })()")
    assert first and "running" in first or "blocked" in first or "done" in first or "failed" in first
    assert browser.js("document.documentElement.scrollWidth <= window.innerWidth")
    keep_shot(browser, "phone-list.png")
    browser.js("(() => { document.querySelector('#phoneList .ph-row').click(); return 1; })()")
    browser.wait("document.getElementById('panel').classList.contains('open') || getComputedStyle(document.getElementById('panel')).display !== 'none'")
    keep_shot(browser, "phone-panel.png")
    assert console_errors(browser) == 0


def test_filters_button_expands_and_the_office_toggle_shows_the_canvas_anyway(browser, base):
    open_demo(browser, base, "#still=1")
    narrow(browser)
    browser.wait(f"{ROWS} >= 10")
    browser.js("(() => { document.querySelector('#phoneBar button').click(); return 1; })()")
    assert browser.js("getComputedStyle(document.getElementById('fText')).display") != "none"
    keep_shot(browser, "phone-filters.png")
    browser.js("(() => { document.querySelector('#phoneBar button').click(); return 1; })()")
    browser.js("(() => { document.querySelectorAll('#phoneBar button')[1].click(); return 1; })()")
    assert browser.js(STAGE_SHOWN) is True and browser.js(LIST_SHOWN) is False
    assert browser.js("document.querySelectorAll('#phoneBar button')[1].textContent") == "list"
    keep_shot(browser, "phone-office.png")
    browser.js("(() => { document.querySelectorAll('#phoneBar button')[1].click(); return 1; })()")
    assert browser.js(LIST_SHOWN) is True
    assert console_errors(browser) == 0


def test_wide_window_is_untouched_and_off_flag_and_pref_keep_the_office(browser, base):
    open_demo(browser, base, "#still=1&off=phone")
    narrow(browser)
    assert browser.js("document.getElementById('phoneList')") is None
    assert browser.js(STAGE_SHOWN) is True
    assert console_errors(browser) == 0


def test_forced_phone_flag_on_a_wide_window_and_text_only_rows(browser, base):
    open_demo(browser, base, "#still=1&phone=1")
    browser.wait(f"{ROWS} >= 10")
    assert browser.js("document.querySelectorAll('#phoneList img, #phoneList script').length") == 0
    assert browser.js("krOffice.modules().find(m => m.name === 'phone').state") == "ok"
    assert console_errors(browser) == 0
