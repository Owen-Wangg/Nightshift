# ruff: noqa: F811
"""kr office module "fame" in Chromium: the hall of fame and its trophies (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
    wait_frame,
)


def test_hall_draws_in_its_room_and_the_page_stays_quiet(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'fame').state === 'ok'")
    wait_frame(browser, 30)
    keep_shot(browser, "fame-demo.png")
    browser.js("(() => { krOffice.api('fame').camera.zoomTo({ x: 1208, y: 8, w: 184, h: 116 }, 0); return 1; })()")
    wait_frame(browser, 5)
    keep_shot(browser, "fame-zoom.png")
    browser.js("(() => { krOffice.api('fame').camera.reset(0); return 1; })()")
    assert browser.js("krOffice.modules().find(m => m.name === 'fame').state") == "ok"
    room = browser.js("krOffice.api('fame').rooms.get('fame')")
    assert room["x"] >= 1200 and room["x"] + room["w"] <= 1400 and room["y"] >= 0 and room["y"] + room["h"] <= 130
    regions = browser.js("krOffice.api('fame').regions.list()")
    assert len(regions) == 5
    for r in regions:
        assert r["x"] >= room["x"] and r["y"] >= room["y"]
        assert r["x"] + r["w"] <= room["x"] + room["w"] and r["y"] + r["h"] <= room["y"] + room["h"], r
    assert console_errors(browser) == 0


def test_trophy_opens_the_list_and_escape_returns(browser, base):
    open_demo(browser, base)
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Trophy: Biggest diff'));"
               " b.focus(); b.click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    keep_shot(browser, "fame-panel.png")
    text = browser.js("document.querySelector('.kro-dialog').textContent")
    for title in ("Fastest successful job", "Longest successful run", "Biggest diff", "Longest streak without a failure", "Most jobs in a day"):
        assert title in text
    assert "+150" in text and "x2" in text and "loaded in this window only" in text
    assert browser.js("krOffice.api('fame').camera.zoomed()") is True
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog') && krOffice.api('fame').camera.zoomed() === false")


def test_module_can_be_switched_off_and_still_mode_works(browser, base):
    open_demo(browser, base, "#off=fame")
    assert browser.js("krOffice.modules().find(m => m.name === 'fame').state") == "off"
    open_demo(browser, base, "#still=1")
    assert browser.js("krOffice.modules().find(m => m.name === 'fame').state") == "ok"
    assert console_errors(browser) == 0
