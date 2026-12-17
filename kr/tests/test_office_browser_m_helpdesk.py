# ruff: noqa: F811
"""The health chip of kr office in Chromium (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

CHIP = "document.getElementById('kroHealth')"


def test_the_chip_is_in_the_header_and_names_the_worst_problem_in_words(browser, base):
    open_demo(browser, base, "#still=1&health=session")
    browser.wait(f"{CHIP} && {CHIP}.textContent.startsWith('session')")
    assert browser.js(f"{CHIP}.parentElement.tagName") == "HEADER"
    assert browser.js(f"{CHIP}.textContent") == "session billed, no jobs running"  # the problem, not "kr stop"
    assert browser.js(f"{CHIP}.getAttribute('data-status')") == "warn"
    assert browser.js("document.querySelectorAll('#regions button[aria-label^=\"Help desk\"]').length") == 0  # no room, no region
    keep_shot(browser, "health-chip-warn.png")
    assert console_errors(browser) == 0


def test_click_opens_the_panel_with_copy_only_commands_and_escape_closes(browser, base):
    open_demo(browser, base, "#still=1&health=session")
    browser.wait(f"{CHIP} && {CHIP}.textContent.startsWith('session')")
    browser.js(f"(() => {{ {CHIP}.click(); return 1; }})()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    for part in ("AWS login", "Session", "Job data", "Nightshift version", "ns stop", "ns upgrade", "WARNING", "read-only"):
        assert part in text, part
    assert browser.js("document.querySelectorAll('.kro-dialog button[aria-label^=\"Copy the command\"]').length") == 2
    keep_shot(browser, "helpdesk-panel.png")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog')")
    assert console_errors(browser) == 0


def test_an_expired_login_shows_the_login_command_and_all_fine_shows_all_ok(browser, base):
    open_demo(browser, base, "#still=1&health=aws")
    browser.wait(f"{CHIP} && {CHIP}.textContent.startsWith('AWS login')")
    assert browser.js(f"{CHIP}.textContent") == "AWS login expired"
    assert browser.js(f"{CHIP}.getAttribute('data-status')") == "bad"
    browser.js(f"(() => {{ {CHIP}.click(); return 1; }})()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    assert "aws sso login --profile demo" in text and "PROBLEM" in text
    browser.run("press", "Escape")
    open_demo(browser, base, "#still=1&health=ok")
    browser.wait(f"{CHIP} && {CHIP}.textContent === 'ALL OK'")
    assert browser.js(f"{CHIP}.getAttribute('data-status')") == "ok"
    keep_shot(browser, "health-chip-ok.png")
    assert console_errors(browser) == 0


def test_off_flag_removes_the_chip(browser, base):
    open_demo(browser, base, "#still=1&off=helpdesk")
    assert browser.js("krOffice.modules().find(m => m.name === 'helpdesk').state") == "off"
    assert browser.js(f"{CHIP} === null") is True
