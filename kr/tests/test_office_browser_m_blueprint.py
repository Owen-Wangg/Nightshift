"""The flow blueprint of kr office in Chromium (?demo=1). Opt in with KR_BROWSER_TESTS=1, like test_office_browser.py."""

# ruff: noqa: F811
from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401  (the fixtures are used by name)
    base,
    browser,
    click_logical,
    console_errors,
    keep_shot,
    logical_to_client,
    open_demo,
    pin_day,
    pytestmark,
    s3,
)

REGIONS = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))"


def wait_for_sheet(browser):
    browser.wait(f"{REGIONS}.some(l => l.startsWith('Open the flow blueprint: orders'))")


def sheet_pixels(browser):
    """How many pixels of the sheet's area on the canvas are blue-ish (the paper) and how many are not the wall."""
    return browser.js("(() => { const cv = document.getElementById('cv'), k = cv.width / 1200, c = cv.getContext('2d');"
                      " const d = c.getImageData(Math.round(236 * k), Math.round(136 * k), Math.round(60 * k), Math.round(30 * k)).data;"
                      " let blue = 0; for (let i = 0; i < d.length; i += 4) if (d[i + 2] > d[i] + 25) blue++;"
                      " return { blue, total: d.length / 4 }; })()")


def test_blueprint_is_drawn_on_the_boardroom_wall_from_the_demo_jobs(browser, base):
    open_demo(browser, base)
    assert {m["name"]: m["state"] for m in browser.js("krOffice.modules()")}["blueprint"] == "ok"
    wait_for_sheet(browser)
    time.sleep(0.5)
    pixels = sheet_pixels(browser)
    assert pixels["blue"] > pixels["total"] * 0.3  # the paper covers the sheet
    labels = browser.js(REGIONS)
    assert any("flow blueprint" in label.lower() and "orders, running" in label for label in labels)
    assert "Hide the flow blueprint from the wall" in labels
    keep_shot(browser, "blueprint-wall.png")
    assert console_errors(browser) == 0


def test_enter_opens_the_zoomed_blueprint_and_a_box_opens_its_job(browser, base):
    open_demo(browser, base)
    wait_for_sheet(browser)
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Open the flow blueprint')); b.focus(); return 1; })()")
    browser.run("press", "Enter")
    browser.wait("document.querySelector('[role=dialog] .bp-n') !== null")
    info = browser.js("(() => { const d = document.querySelector('[role=dialog]');"
                      " return { tabs: Array.from(d.querySelectorAll('.bp-tabs button')).map(b => b.textContent),"
                      " cols: Array.from(d.querySelectorAll('.bp-col h4')).map(h => h.textContent),"
                      " nodes: d.querySelectorAll('button.bp-n').length, ghosts: d.querySelectorAll('div.bp-n').length,"
                      " states: Array.from(d.querySelectorAll('.bp-n')).map(n => n.dataset.state),"
                      " imgs: d.querySelectorAll('img, script').length, lineW: d.querySelector('.bp-lines').width,"
                      " drawn: (() => { const c = d.querySelector('.bp-lines'); const p = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < p.length; i += 4) if (p[i]) n++; return n; })() }; })()")
    assert info["cols"][:4] == ["Plan", "Work", "Test", "Fix 1"] and info["cols"][-3:] == ["Review 2", "Integrate", "Final test"] or "Review" in info["cols"]
    assert info["nodes"] == 8 and info["ghosts"] == 4 and info["imgs"] == 0
    assert {"done", "failed", "running", "pending"} <= set(info["states"])
    assert info["tabs"] and any(t.startswith("orders") for t in info["tabs"])  # more than one group: tabs
    assert info["lineW"] > 100 and info["drawn"] > 200  # the connectors are drawn
    keep_shot(browser, "blueprint-panel.png")
    browser.js("(() => { document.querySelector('[role=dialog] button.bp-n[data-state=failed]').focus(); return 1; })()")
    browser.run("press", "Space")
    browser.wait("document.getElementById('panel').classList.contains('open')")
    assert browser.js("document.querySelector('[role=dialog]')") is None  # the blueprint closed, the job panel is open
    assert browser.js("document.getElementById('pTitle').textContent") != ""
    assert console_errors(browser) == 0


def test_tabs_show_the_group_by_batch_and_role_for_jobs_without_flow_data(browser, base):
    open_demo(browser, base)
    wait_for_sheet(browser)
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Open the flow blueprint')).click(); return 1; })()")
    browser.wait("document.querySelector('[role=dialog] .bp-tabs button') !== null")
    browser.js("(() => { Array.from(document.querySelectorAll('[role=dialog] .bp-tabs button')).find(b => b.textContent.startsWith('flow release')).click(); return 1; })()")
    browser.wait("document.querySelector('[role=dialog] .bp-info').textContent.includes('Grouped by batch and role')")
    cols = browser.js("Array.from(document.querySelectorAll('[role=dialog] .bp-col h4')).map(h => h.textContent)")
    assert cols == ["Plan", "Review"]
    assert browser.js("document.querySelectorAll('[role=dialog] .bp-n').length") == 2
    browser.run("press", "Escape")
    assert browser.js("document.querySelector('[role=dialog]')") is None


def test_the_pref_hides_the_sheet_and_keeps_a_way_back(browser, base):
    open_demo(browser, base)
    pin_day(browser)  # at night the ambience module tints the bare wall blue as well
    wait_for_sheet(browser)
    time.sleep(0.5)
    shown = sheet_pixels(browser)["blue"]
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label') === 'Hide the flow blueprint from the wall').click(); return 1; })()")
    browser.wait(f"{REGIONS}.includes('Show the flow blueprint on the wall')")
    assert browser.js("localStorage.getItem('kr-office-pref-blueprint')") == "false"
    time.sleep(0.5)
    assert sheet_pixels(browser)["blue"] < shown * 0.6  # the wall is back
    keep_shot(browser, "blueprint-hidden.png")
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label') === 'Show the flow blueprint on the wall').click(); return 1; })()")
    browser.wait(f"{REGIONS}.includes('Hide the flow blueprint from the wall')")
    assert browser.js("localStorage.getItem('kr-office-pref-blueprint')") == "true"


def test_a_click_on_the_sheet_with_the_mouse_opens_the_panel(browser, base):
    open_demo(browser, base)
    wait_for_sheet(browser)
    click_logical(browser, 300, 150)
    browser.wait("document.querySelector('[role=dialog] .bp-wrap') !== null")
    assert logical_to_client(browser, 300, 150)
    browser.run("press", "Escape")
    assert browser.js("document.querySelector('[role=dialog]')") is None
