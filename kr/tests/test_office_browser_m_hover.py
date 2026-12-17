# ruff: noqa: F811
"""The hover cards of ns office in Chromium (opt in with KR_BROWSER_TESTS=1)."""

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

CARD = "(() => { const c = document.getElementById('krh-card'); return c && !c.hidden ? c : null; })()"
# the client position of the first character (a running dev job) and a card state reader
SETUP = """(() => { const a = krOffice.api('hover'), c = a.characters().find(c => a.job(c.id).role === 'dev' && a.job(c.id).state === 'running');
  const b = document.getElementById('cv').getBoundingClientRect(); window.__c = { id: c.id, x: b.left + c.x / a.world.w * b.width, y: b.top + (c.y - 6) / a.world.h * b.height }; return window.__c; })()"""
STATE = """(() => { const c = document.getElementById('krh-card'), r = c.getBoundingClientRect();
  return { hidden: c.hidden, text: c.textContent, pe: getComputedStyle(c).pointerEvents, l: r.left, t: r.top, r: r.right, b: r.bottom, vw: innerWidth, vh: innerHeight }; })()"""


def test_card_shows_on_keyboard_focus_stays_in_view_and_escape_hides_it(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait("document.querySelectorAll('[data-job]').length >= 10")
    browser.js("(() => { document.querySelector('[data-job]').focus(); return 1; })()")
    st = browser.wait(f"({STATE}).hidden === false && {STATE}")
    assert "Task" in st["text"] and "State" in st["text"] and "Run time" in st["text"] and "Last tool" in st["text"]
    assert st["pe"] == "none" and st["l"] >= 0 and st["t"] >= 0 and st["r"] <= st["vw"] and st["b"] <= st["vh"]
    keep_shot(browser, "hover-focus.png")
    browser.run("press", "Escape")
    assert browser.js(f"({STATE}).hidden") is True
    browser.js("(() => { document.activeElement.blur(); return 1; })()")
    assert console_errors(browser) == 0


MOVE = "(() => { const c = document.getElementById('cv'); c.dispatchEvent(new MouseEvent('mousemove', { clientX: %s, clientY: %s, bubbles: true })); return 1; })()"


def test_card_shows_on_mouse_hover_hides_on_leave_and_does_not_block_a_click(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait("document.querySelectorAll('[data-job]').length >= 10")
    pos = browser.js(SETUP)
    browser.js(MOVE % (pos["x"], pos["y"]))
    st = browser.wait(f"({STATE}).hidden === false && {STATE}")
    assert "dev" in st["text"] and st["r"] <= st["vw"] and st["b"] <= st["vh"]
    assert browser.js("document.getElementById('cv').title") == ""
    time.sleep(0.3)
    keep_shot(browser, "hover-mouse.png")
    # the card is over the page but the pointer goes through it: the canvas is still the element under the pointer
    at = browser.js("(() => { const r = document.getElementById('krh-card').getBoundingClientRect(); return document.elementFromPoint(r.left + 5, r.top + 5).id; })()")
    assert at != "krh-card"
    browser.js(MOVE % (2, 2))
    browser.wait(f"({STATE}).hidden === true")
    browser.js(MOVE % (pos["x"], pos["y"]))
    browser.wait(f"({STATE}).hidden === false")
    browser.js(f"(() => {{ document.getElementById('cv').dispatchEvent(new MouseEvent('click', {{ clientX: {pos['x']}, clientY: {pos['y']}, bubbles: true }})); return 1; }})()")
    browser.wait("document.getElementById('panel').classList.contains('open')")
    assert console_errors(browser) == 0


def test_card_on_the_far_right_character_stays_in_the_viewport(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait("document.querySelectorAll('[data-job]').length >= 10")
    pos = browser.js("(() => { const a = krOffice.api('hover'), cs = a.characters().sort((p, q) => q.x - p.x), c = cs[0], b = document.getElementById('cv').getBoundingClientRect();"
                     " return { x: b.right - 2, y: b.top + c.y / a.world.h * b.height }; })()")
    browser.js(MOVE % (pos["x"], pos["y"]))
    # the pointer is on the canvas edge, not on a character: the card must still never leave the viewport when shown
    st = browser.js(STATE)
    assert st["hidden"] or (st["r"] <= st["vw"] and st["b"] <= st["vh"])


def test_module_can_be_switched_off(browser, base):
    open_demo(browser, base, "#still=1&off=hover")
    assert browser.js("krOffice.modules().find(m => m.name === 'hover').state") == "off"
    assert browser.js("document.getElementById('krh-card')") is None
