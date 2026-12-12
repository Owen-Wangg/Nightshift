# ruff: noqa: F811
"""kr office module "accountant" in a real browser (opt in with KR_BROWSER_TESTS=1, see test_office_browser.py)."""

from __future__ import annotations

import pytest
from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    module_api,
    open_demo,
    pytestmark,
    s3,
)

PREF = "kr-office-pref-module-accountant"


@pytest.fixture
def accountant_on(browser, base):
    """The demo page with the accountant switched on (it is opt-in, off by default)."""
    open_demo(browser, base)
    browser.js(f"(() => {{ localStorage.setItem('{PREF}', 'true'); return 1; }})()")
    open_demo(browser, base)
    yield
    browser.js(f"(() => {{ localStorage.removeItem('{PREF}'); localStorage.removeItem('kr-office-pref-accountant-budget'); return 1; }})()")


def open_ledger(browser):
    """The settings dialog has an "Open: accountant" button: it opens the ledger."""
    browser.js("(() => { document.getElementById('bSettings').click(); return 1; })()")
    browser.wait("Array.from(document.querySelectorAll('.kro-dialog button')).some(b => b.textContent === 'Open: accountant')")
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-dialog button')).find(b => b.textContent === 'Open: accountant').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog .kro-acct')")


def test_accountant_is_off_by_default_and_has_no_room(browser, base):
    open_demo(browser, base)
    assert browser.js("krOffice.modules().find(m => m.name === 'accountant').state") == "off"
    assert not any("ccountant" in (x or "") for x in browser.js("Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))"))
    browser.js("(() => { document.getElementById('bSettings').click(); return 1; })()")
    browser.wait("document.querySelector('.kro-dialog') !== null")
    assert browser.js("Array.from(document.querySelectorAll('.kro-dialog button')).some(b => b.textContent === 'Open: accountant')") is False


def test_accountant_dialog_opens_from_the_settings(browser, base, accountant_on):
    assert browser.js("krOffice.modules().find(m => m.name === 'accountant').state") == "ok"
    open_ledger(browser)
    text = browser.js("document.querySelector('.kro-dialog').textContent")
    assert "estimates only" in text.lower() and "Per session" in text and "Per batch" in text and "Per job" in text
    assert "Kiro credits" in text and "not included" in text.lower()
    assert "AgentCore pricing page" in text and "0.1276" in text and "0.0169" in text
    # every figure carries a "~" and the word estimate is in the panel
    figures = browser.js("Array.from(document.querySelectorAll('.kro-acct td.n')).map(x => x.textContent).filter(x => x.includes('$'))")
    assert figures and all(x.startswith("~$") for x in figures)
    assert browser.js("document.querySelectorAll('.kro-acct button.job').length") > 0
    keep_shot(browser, "accountant-panel.png")
    browser.js("(() => { document.querySelector('.kro-dialog button[aria-label=Close]').click(); return 1; })()")
    assert browser.js("!document.querySelector('.kro-dialog')")
    assert console_errors(browser) == 0


def test_accountant_follows_the_off_flag(browser, base):
    open_demo(browser, base, "#off=accountant")
    assert browser.js("krOffice.modules().find(m => m.name === 'accountant').state") == "off"


def test_accountant_budget_alarm_in_the_demo_and_with_a_set_budget(browser, base, accountant_on):
    module_api(browser)
    # the demo budget puts the estimate at 85 %: the near state
    open_ledger(browser)
    browser.wait("!!document.querySelector('.kro-dialog .kro-acct [data-level]')")
    assert browser.js("document.querySelector('.kro-acct [data-level]').getAttribute('data-level')") == "near"
    text = browser.js("document.querySelector('.kro-acct [data-level]').textContent")
    assert "estimate" in text and "not your AWS bill" in text and "demo budget" in text
    # set a tiny budget: over
    browser.js("(() => { const i = document.querySelector('.kro-acct input[type=number]'); i.value = '0.01';"
               " Array.from(document.querySelectorAll('.kro-acct button')).find(b => b.textContent === 'set budget').click(); return 1; })()")
    assert browser.js("document.querySelector('.kro-acct [data-level]').getAttribute('data-level')") == "over"
    assert browser.js("window.__api.t1.prefs.get('accountant-budget', 0)") == 0.01
    # a bad value is refused and the pref stays
    browser.js("(() => { const i = document.querySelector('.kro-acct input[type=number]'); i.value = 'x';"
               " Array.from(document.querySelectorAll('.kro-acct button')).find(b => b.textContent === 'set budget').click(); return 1; })()")
    assert browser.js("window.__api.t1.prefs.get('accountant-budget', 0)") == 0.01
    keep_shot(browser, "accountant-alarm-panel.png")
    # a large budget: ok; clearing it goes back to the demo budget
    browser.js("(() => { const i = document.querySelector('.kro-acct input[type=number]'); i.value = '100000';"
               " Array.from(document.querySelectorAll('.kro-acct button')).find(b => b.textContent === 'set budget').click(); return 1; })()")
    assert browser.js("document.querySelector('.kro-acct [data-level]').getAttribute('data-level')") == "ok"
    browser.js("(() => { document.querySelector('.kro-dialog button[aria-label=Close]').click(); return 1; })()")
    browser.js("(() => { window.__api.t1.prefs.remove('accountant-budget'); return 1; })()")
    assert console_errors(browser) == 0
