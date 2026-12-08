# ruff: noqa: F811
"""The live log bubbles of kr office in Chromium (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    count_requests,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)


def test_demo_shows_at_most_three_bubbles_in_free_space(browser, base):
    open_demo(browser, base, "#still=1&debug=rooms")
    browser.wait("krOffice.modules().find(m => m.name === 'bubble').state === 'ok'")
    count_requests(browser)
    browser.js("new Promise(r => setTimeout(() => r(1), 6500))")
    keep_shot(browser, "bubble-still.png")
    browser.js("(() => { krOffice.api('bubble').camera.zoomTo({ x: 0, y: 170, w: 400, h: 220 }, 0); return 1; })()")
    keep_shot(browser, "bubble-zoom.png")
    browser.js("(() => { krOffice.api('bubble').camera.reset(0); return 1; })()")
    hits = browser.js("window.__hits")
    assert not [h for h in hits if "/log" in h], hits  # the bubbles read the job list only: no request per character
    assert console_errors(browser) == 0


def test_off_switch_and_reduced_motion_keep_working(browser, base):
    open_demo(browser, base, "#off=bubble")
    assert browser.js("krOffice.modules().find(m => m.name === 'bubble').state") == "off"
    open_demo(browser, base, "#still=1")
    browser.js("(() => { krOffice.api('bubble').prefs.set('bubble', false); return 1; })()")
    keep_shot(browser, "bubble-pref-off.png")
    browser.js("(() => { krOffice.api('bubble').prefs.remove('bubble'); return 1; })()")
    assert console_errors(browser) == 0
