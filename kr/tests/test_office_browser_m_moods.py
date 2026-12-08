"""Moods on faces in Chromium: the demo shows a smile, a frown and a sweat drop, the switch turns them off (opt in: KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import test_office_browser as tob
from test_office_browser import console_errors, keep_shot, module_api, open_demo, pin_day, pytestmark  # noqa: F401

s3, base, browser = tob.s3, tob.base, tob.browser  # the fixtures of the office browser tests

CHEEKS = (
    "(() => { const cv = document.getElementById('cv'), d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;"
    " let n = 0; for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - 229) < 3 && Math.abs(d[i + 1] - 143) < 3 && Math.abs(d[i + 2] - 134) < 3) n++;"
    " return n; })()"
)


def test_demo_shows_moods_on_faces_and_the_switch_hides_them(browser, base):
    open_demo(browser, base)
    module_api(browser)
    pin_day(browser)  # the night lighting follows the machine clock and tints the cheek colour
    browser.wait(f"{CHEEKS} > 0")
    keep_shot(browser, "moods-demo.png")
    browser.js("(() => { window.__api.t1.prefs.set('events', false); return 1; })()")
    browser.wait(f"{CHEEKS} === 0")
    keep_shot(browser, "moods-off.png")
    browser.js("(() => { window.__api.t1.prefs.set('events', true); return 1; })()")
    browser.wait(f"{CHEEKS} > 0")
    assert console_errors(browser) == 0


def test_moods_with_a_still_page_and_a_module_switched_off_by_url(browser, base):
    tob.open_page(browser, f"{base}/?token=tok&demo=1#still=1")
    browser.wait("krOffice.modules().length >= 12 && document.querySelectorAll('.note').length > 0")
    pin_day(browser)  # same: no night tint on the cheeks
    browser.wait(f"{CHEEKS} > 0")
    keep_shot(browser, "moods-still.png")
    tob.open_page(browser, f"{base}/?token=tok&demo=1#off=events")
    browser.wait("document.querySelectorAll('.note').length > 0")
    assert browser.js(CHEEKS) == 0
    assert console_errors(browser) == 0
