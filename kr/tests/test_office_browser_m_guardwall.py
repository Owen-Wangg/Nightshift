# ruff: noqa: F811
"""The guard wall of kr office in Chromium (opt in with KR_BROWSER_TESTS=1, see test_office_browser.py)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    click_logical,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

NOTES = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => l.startsWith('Guard'))"


def wall_ready(browser):
    browser.wait(f"{NOTES}.length > 1")
    return browser.js(NOTES)


def test_demo_wall_pins_notes_sorted_by_count_and_opens_a_panel_with_job_links(browser, base):
    open_demo(browser, base)
    labels = wall_ready(browser)
    assert labels[0].startswith("Guard wall leaderboard")
    assert labels[1].startswith("Guard block, 6 times: git push to main")  # 3 + 2 whole-log counts and the live line of a running job
    keep_shot(browser, "guardwall-wall.png")
    click_logical(browser, 1038, 292)  # the first note
    info = browser.wait("(() => { const d = document.querySelector('[role=dialog]'); return d && { text: d.textContent,"
                        " jobs: d.querySelectorAll('.gw-jobs button').length }; })()")
    assert "git push to main is not allowed" in info["text"] and "Hint: push your own" in info["text"]
    assert info["jobs"] >= 3
    keep_shot(browser, "guardwall-note.png")
    browser.js("(() => { document.querySelector('.gw-jobs button').click(); return 1; })()")
    assert browser.js("document.querySelector('[role=dialog]')") is None
    assert browser.wait("document.getElementById('panel').classList.contains('open')") is True


def test_leaderboard_opens_from_the_keyboard_and_a_row_opens_its_note(browser, base):
    open_demo(browser, base)
    wall_ready(browser)
    browser.js("(() => { document.querySelector('#regions button[aria-label^=\"Guard wall leaderboard\"]').focus(); return 1; })()")
    browser.run("press", "Enter")
    rows = browser.wait("(() => { const d = document.querySelector('[role=dialog]'); return d && d.querySelectorAll('.gw-list button').length; })()")
    assert rows >= 4
    keep_shot(browser, "guardwall-board.png")
    browser.js("(() => { document.querySelectorAll('.gw-list button')[1].click(); return 1; })()")
    assert "Guard block x" in browser.js("document.querySelector('[role=dialog] strong').textContent")
    browser.run("press", "Escape")
    assert browser.js("document.querySelector('[role=dialog]')") is None


def test_pref_off_removes_the_wall_and_it_comes_back(browser, base):
    open_demo(browser, base)
    wall_ready(browser)
    browser.js("(() => { window.__api = window.__api || {}; return 1; })()")
    assert browser.js("krOffice.register({ name: 'gwt', init(api) { window.__api.gwt = api; } })") is True
    browser.js("(() => { window.__api.gwt.prefs.set('guardwall', false); return 1; })()")
    assert browser.wait(f"{NOTES}.length === 0") is True
    keep_shot(browser, "guardwall-off.png")
    browser.js("(() => { window.__api.gwt.prefs.set('guardwall', true); return 1; })()")
    assert browser.wait(f"{NOTES}.length > 1")
    browser.js("(() => { window.__api.gwt.prefs.remove('guardwall'); return 1; })()")
    assert console_errors(browser) == 0


def test_the_module_stays_on_and_the_console_stays_quiet(browser, base):
    open_demo(browser, base)
    wall_ready(browser)
    assert browser.js("krOffice.modules().find(m => m.name === 'guardwall').state") == "ok"
    assert console_errors(browser) == 0
