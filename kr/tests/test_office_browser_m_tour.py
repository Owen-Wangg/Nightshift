# ruff: noqa: F811
"""The first-time tour of kr office in Chromium (opt in with KR_BROWSER_TESTS=1; KR_BROWSER_SHOTS=<folder> keeps pictures)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pin_day,
    pytestmark,
    s3,
)

CARD = "document.getElementById('kroTour')"
TITLE = f"(() => {{ const c = {CARD}; return c ? c.querySelector('strong').textContent : null; }})()"
FLAG = "localStorage.getItem('kr-office-pref-tour-seen')"


def test_tour_is_not_forced_on_an_automated_browser_or_still_page(browser, base):
    open_demo(browser, base, "#still=1")
    assert browser.js(f"{CARD} === null") is True
    assert browser.js(f"{FLAG} === null") is True
    assert console_errors(browser) == 0


def test_tour_walks_every_room_by_keyboard_and_remembers_only_a_flag(browser, base):
    open_demo(browser, base, "#tour=1")
    pin_day(browser)
    browser.wait(f"{CARD} !== null")
    assert browser.js("document.activeElement.textContent") == "Next"
    first = browser.js(TITLE)
    keep_shot(browser, "tour-welcome.png")
    seen = [first]
    for _ in range(30):
        browser.run("press", "ArrowRight")
        title = browser.js(TITLE)
        if title is None:
            break
        seen.append(title)
        if title in ("War room", "Server room", "Guard wall and replay", "Lobby"):
            keep_shot(browser, "tour-" + title.lower().replace(" ", "-") + ".png")
    assert len(seen) >= 12 and "War room" in seen and "Server room" in seen and "Lobby" in seen
    assert browser.js(f"{CARD} === null") is True
    assert browser.js(FLAG) == "true"
    stored = browser.js("Object.keys(localStorage).filter(k => k.includes('tour'))")
    assert stored == ["kr-office-pref-tour-seen"]
    assert console_errors(browser) == 0


def test_escape_skips_and_back_works_and_extras_reopens(browser, base):
    open_demo(browser, base, "#tour=1")
    browser.wait(f"{CARD} !== null")
    browser.run("press", "ArrowRight")
    browser.run("press", "ArrowRight")
    third = browser.js(TITLE)
    browser.run("press", "ArrowLeft")
    assert browser.js(TITLE) != third
    browser.run("press", "Escape")
    browser.wait(f"{CARD} === null")
    assert browser.js(FLAG) == "true"
    # reopen from Office extras
    browser.js("(() => { document.getElementById('kroExtras').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-tourx button')")
    keep_shot(browser, "tour-extras.png")
    browser.js("(() => { document.querySelector('.kro-tourx button').click(); return 1; })()")
    browser.wait(f"{CARD} !== null && !document.querySelector('.kro-dialog')")
    assert browser.js("document.activeElement.textContent") == "Next"
    assert browser.js(TITLE) == "Welcome to the office"
    browser.js("(() => { Array.from(document.querySelectorAll('#kroTour button')).find(b => b.textContent === 'Skip tour').click(); return 1; })()")
    browser.wait(f"{CARD} === null")
    assert console_errors(browser) == 0


def test_off_switch_removes_the_tour(browser, base):
    open_demo(browser, base, "#tour=1&off=tour")
    assert browser.js(f"{CARD} === null") is True
    assert browser.js("krOffice.modules().find(m => m.name === 'tour').state") == "off"
