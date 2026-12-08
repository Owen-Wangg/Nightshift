"""kr office module "accountant" in a real browser (opt in with KR_BROWSER_TESTS=1, see test_office_browser.py)."""

from __future__ import annotations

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

BUTTONS = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))"


def test_accountant_room_panel_and_keyboard_in_the_demo(browser, base):  # noqa: F811
    open_demo(browser, base)
    labels = browser.js(BUTTONS)
    assert any(x.startswith("Wall display: estimated spend today") for x in labels)
    assert any(x.startswith("Accountant desk") for x in labels)
    module_api(browser)
    browser.js("(() => { const a = window.__api.t1; a.camera.zoomTo(a.rooms.get('ledger'), 0); return 1; })()")
    keep_shot(browser, "accountant-room.png")
    # the keyboard button opens the dialog (a click without a pointer has detail 0)
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Accountant desk'));"
               " b.focus(); b.click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog .kro-acct')")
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


def test_accountant_can_be_switched_off_and_on_with_its_pref(browser, base):  # noqa: F811
    open_demo(browser, base)
    module_api(browser)
    browser.js("(() => { window.__api.t1.prefs.set('accountant', false); return 1; })()")
    browser.wait(f"{BUTTONS}.some(x => x.startsWith('The accountant is hidden'))")
    assert not any(x.startswith("Accountant desk") for x in browser.js(BUTTONS))
    browser.js("(() => { document.querySelector('#regions button[aria-label^=\"The accountant is hidden\"]').click(); return 1; })()")
    browser.wait(f"{BUTTONS}.some(x => x.startsWith('Accountant desk'))")
    assert console_errors(browser) == 0


def test_accountant_follows_the_off_flag(browser, base):  # noqa: F811
    open_demo(browser, base, "#off=accountant")
    assert not any("ccountant" in x for x in browser.js(BUTTONS))
    assert browser.js("krOffice.modules().find(m => m.name === 'accountant').state") == "off"


def test_accountant_room_in_the_whole_office(browser, base):  # noqa: F811
    open_demo(browser, base)
    keep_shot(browser, "accountant-office.png")


def test_accountant_budget_alarm_in_the_demo_and_with_a_set_budget(browser, base):  # noqa: F811
    open_demo(browser, base)
    module_api(browser)
    # the demo budget puts the estimate at 85 %: the near state
    browser.wait("document.querySelector('#regions button[aria-label^=\"Accountant desk\"]') !== null")
    browser.js("(() => { const a = window.__api.t1; a.camera.zoomTo(a.rooms.get('ledger'), 0); return 1; })()")
    browser.js("(() => { document.querySelector('#regions button[aria-label^=\"Accountant desk\"]').click(); return 1; })()")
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
    browser.js("(() => { window.__api.t1.prefs.set('accountant-budget', 0.01); return 1; })()")
    browser.js("(() => { const a = window.__api.t1; a.camera.zoomTo(a.rooms.get('ledger'), 0); return 1; })()")
    keep_shot(browser, "accountant-alarm-over.png")
    browser.js("(() => { window.__api.t1.prefs.remove('accountant-budget'); return 1; })()")
    assert console_errors(browser) == 0
