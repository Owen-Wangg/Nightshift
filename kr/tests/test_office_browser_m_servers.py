"""kr office module "servers" in a real browser: racks from the demo sessions, the panel and the copy buttons."""

from __future__ import annotations

from test_office_browser import base, browser, console_errors, keep_shot, open_demo, pytestmark, s3

__all__ = ["base", "browser", "pytestmark", "s3"]  # pytest fixtures and the opt-in mark, shared

RACK = "document.querySelectorAll('#regions button[aria-label^=\"Session\"]')"


def test_racks_show_the_demo_sessions_and_the_page_stays_quiet(browser, base):
    open_demo(browser, base)
    browser.wait(f"{RACK}.length === 4")
    labels = browser.js(f"Array.from({RACK}).map(b => b.getAttribute('aria-label'))")
    assert any("over the 8 h limit" in x for x in labels) or any("near the 8 h limit" in x for x in labels)
    assert all(x.endswith("Open details") for x in labels)
    assert browser.js("krOffice.modules().find(m => m.name === 'servers').state") == "ok"
    keep_shot(browser, "servers-room.png")
    assert console_errors(browser) == 0


def test_clicking_a_rack_zooms_and_the_panel_copies_commands_only(browser, base):
    open_demo(browser, base)
    browser.wait(f"{RACK}.length === 4")
    browser.js("(() => { window.__copied = []; navigator.clipboard.writeText = t => { window.__copied.push(t); return Promise.resolve(); }; return 1; })()")
    browser.js(f"(() => {{ {RACK}[0].focus(); return 1; }})()")
    browser.run("press", "Enter")  # the keyboard works like the mouse
    browser.wait("!!document.querySelector('.kro-dialog')")
    assert browser.js("krOffice.api('servers') === null") is False  # a module api exists while ok
    assert browser.js("document.querySelector('.kro-head strong').textContent").startswith("Session ")
    text = browser.js("document.querySelector('.kro-body').textContent")
    assert "time left" in text and "idle for" in text and "running jobs" in text
    keep_shot(browser, "servers-panel.png")
    buttons = browser.js("Array.from(document.querySelectorAll('.kro-body button')).map(b => b.textContent)")
    assert buttons[-1] == "copy: kr sessions" and buttons[0].startswith("copy: kr stop --session ")
    browser.js("(() => { document.querySelector('.kro-body button').click(); return 1; })()")
    browser.wait("window.__copied.length === 1")
    assert browser.js("window.__copied[0]").startswith("kr stop --session ")
    assert browser.js("document.querySelector('.kro-body [role=status]').textContent").startswith("copied: ")
    browser.js("(() => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return 1; })()")
    browser.wait("!document.querySelector('.kro-dialog') && krOffice.api('servers') !== null")


def test_the_pref_hides_the_racks_and_keeps_the_switch(browser, base):
    open_demo(browser, base)
    browser.wait(f"{RACK}.length === 4")
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Server room display')); b.click(); return 1; })()")
    browser.wait(f"{RACK}.length === 0")
    labels = browser.js("Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))")
    assert any(x.startswith("Server room display") for x in labels)
    keep_shot(browser, "servers-pref-toggled.png")
    assert console_errors(browser) == 0
