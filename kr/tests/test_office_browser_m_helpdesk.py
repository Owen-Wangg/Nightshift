# ruff: noqa: F811
"""The lobby help desk of kr office in Chromium (opt in with KR_BROWSER_TESTS=1)."""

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

DESK = "Array.from(document.querySelectorAll('#regions button')).filter(b => (b.getAttribute('aria-label') || '').startsWith('Help desk'))"


def zoom(browser):
    browser.js("(() => { krOffice.api('helpdesk').camera.zoomTo({ x: 480, y: 250, w: 160, h: 140 }, 0); return 1; })()")
    time.sleep(0.6)


def test_desk_is_in_the_lobby_overlaps_nothing_and_shows_the_session_sign(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{DESK}.length === 1 && {DESK}[0].getAttribute('aria-label').includes('Session')")
    r = browser.js("krOffice.api('helpdesk').regions.list().find(x => x.id === 'desk')")
    assert 536 <= r["x"] and r["x"] + r["w"] <= 579 and r["y"] >= 320 and r["y"] + r["h"] <= 386, r
    others = browser.js("krOffice.api('helpdesk').regions.list().filter(x => x.id !== 'desk')")
    for o in others:
        assert o["x"] + o["w"] <= r["x"] or o["x"] >= r["x"] + r["w"] or o["y"] + o["h"] <= r["y"] or o["y"] >= r["y"] + r["h"], o
    zoom(browser)
    keep_shot(browser, "helpdesk-warn.png")
    browser.js("(() => { krOffice.api('helpdesk').camera.reset(0); return 1; })()")
    assert console_errors(browser) == 0


def test_click_opens_the_panel_with_copy_only_commands_and_escape_closes(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{DESK}.length === 1")
    browser.js(f"(() => {{ const b = {DESK}[0]; b.focus(); b.click(); return 1; }})()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    for part in ("AWS login", "Session", "Job data", "kr version", "kr stop", "kr upgrade", "WARNING", "read-only"):
        assert part in text, part
    assert browser.js("document.querySelectorAll('.kro-dialog button[aria-label^=\"Copy the command\"]').length") == 2
    keep_shot(browser, "helpdesk-panel.png")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog')")
    assert console_errors(browser) == 0


def test_an_expired_login_shows_the_login_command_and_all_fine_shows_green(browser, base):
    open_demo(browser, base, "#still=1&health=aws")
    browser.wait(f"{DESK}.length === 1 && {DESK}[0].getAttribute('aria-label').includes('AWS login')")
    zoom(browser)
    keep_shot(browser, "helpdesk-login.png")
    browser.js("(() => { krOffice.api('helpdesk').camera.reset(0); return 1; })()")
    browser.js(f"(() => {{ {DESK}[0].click(); return 1; }})()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    assert "aws sso login --profile demo" in text and "PROBLEM" in text
    browser.run("press", "Escape")
    open_demo(browser, base, "#still=1&health=ok")
    browser.wait(f"{DESK}.length === 1 && {DESK}[0].getAttribute('aria-label').includes('everything is fine')")
    zoom(browser)
    keep_shot(browser, "helpdesk-ok.png")
    assert console_errors(browser) == 0


def test_off_flag_removes_the_desk(browser, base):
    open_demo(browser, base, "#still=1&off=helpdesk")
    assert browser.js("krOffice.modules().find(m => m.name === 'helpdesk').state") == "off"
    assert browser.js(f"{DESK}.length") == 0
