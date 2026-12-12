"""kr office module "report" in Chromium: the button in the settings dialog, the text and Markdown forms, the copy button.

Opt in with KR_BROWSER_TESTS=1 (see test_office_browser.py); KR_BROWSER_SHOTS=<folder> keeps pictures to look at.
"""

# ruff: noqa: F811
from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

OPEN_REPORT = """(() => { document.getElementById('bSettings').click(); return 1; })()"""
ENTRY = "Array.from(document.querySelectorAll('.kro-dialog button')).find(b => b.textContent === 'Open: report')"
CLICK_ENTRY = f"(() => {{ {ENTRY}.click(); return 1; }})()"


def test_settings_dialog_has_the_entry_and_opens_the_report(browser, base):
    # today's failures come from the triage fixture
    open_demo(browser, base, "#triage=demo")
    browser.wait("krOffice.modules().find(m => m.name === 'report').state === 'ok'")
    browser.js(OPEN_REPORT)
    browser.wait(f"!!{ENTRY}")
    keep_shot(browser, "report-entry.png")
    browser.js(CLICK_ENTRY)
    browser.wait("!!document.querySelector('.kro-report textarea')")
    text = browser.js("document.querySelector('.kro-report textarea').value")
    assert text.startswith("kr daily report 2026-12-03")
    assert "Failed (" in text and "Branches pushed (" in text and "Flows and fans (" in text and "Estimated cost: ~$" in text
    assert "t2b2" in text and "exit code 124" in text
    keep_shot(browser, "report-text.png")
    browser.js("(() => { document.querySelector('[data-format=markdown]').click(); return 1; })()")
    md = browser.js("document.querySelector('.kro-report textarea').value")
    assert md.startswith("# kr daily report 2026-12-03") and "## Failed (" in md
    assert browser.js("document.querySelector('[data-format=markdown]').getAttribute('aria-pressed')") == "true"
    keep_shot(browser, "report-markdown.png")
    assert console_errors(browser) == 0


def test_copy_button_copies_the_shown_text_and_nothing_is_sent(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'report').state === 'ok'")
    browser.js("(() => { window.__copied = null; Object.defineProperty(navigator, 'clipboard', { configurable: true,"
               " value: { writeText: t => { window.__copied = t; return Promise.resolve(); } } }); return 1; })()")
    browser.js(OPEN_REPORT)
    browser.wait(f"!!{ENTRY}")
    browser.js(CLICK_ENTRY)
    browser.wait("!!document.getElementById('kroReportCopy')")
    browser.js("(() => { window.__posts = 0; const f = window.fetch; window.fetch = function (u, o) { if (o && o.method && o.method !== 'GET') window.__posts++; return f.apply(this, arguments); }; return 1; })()")
    browser.js("(() => { document.getElementById('kroReportCopy').click(); return 1; })()")
    browser.wait("window.__copied !== null")
    assert browser.js("window.__copied === document.querySelector('.kro-report textarea').value") is True
    assert browser.js("document.querySelector('.kro-report .st').textContent") == "Copied."
    assert browser.js("window.__posts") == 0
    assert browser.js("document.querySelector('.kro-report textarea').readOnly") is True
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog')")
    assert console_errors(browser) == 0


def test_off_flag_removes_the_entry_and_still_mode_works(browser, base):
    open_demo(browser, base, "#off=report&still=1")
    assert browser.js("krOffice.modules().find(m => m.name === 'report').state") == "off"
    browser.js(OPEN_REPORT)
    browser.wait("!!document.querySelector('.kro-dialog')")
    time.sleep(0.5)
    assert browser.js(f"!!{ENTRY}") is False
    assert console_errors(browser) == 0
