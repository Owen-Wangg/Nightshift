"""The war room module of kr office in Chromium (opt in with KR_BROWSER_TESTS=1, see test_office_browser.py)."""

from __future__ import annotations

import json

import test_office_browser as tob
from test_office_browser import click_logical, console_errors, keep_shot, module_api, open_demo

pytestmark = tob.pytestmark
# the fixtures of test_office_browser, under the names the tests ask for (an import would shadow the arguments)
s3 = tob.s3
base = tob.base
browser = tob.browser

ROOM_X, ROOM_Y = 808, 108
LABELS = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))"


def wait_tables(browser, n: int) -> list[str]:
    return browser.wait(f"(() => {{ const l = {LABELS}.filter(x => /^Batch /.test(x)); return l.length === {n} && l; }})()")


def refresh(browser) -> None:
    browser.js("(() => { window.__api.t1.refresh(); return 1; })()")


def test_demo_shows_three_tables_then_a_fourth_batch_becomes_plus_one_more(browser, base):
    open_demo(browser, base, "#warroom=demo")
    module_api(browser)
    labels = wait_tables(browser, 3)
    assert any(x.startswith("Batch fan 4a1b2c: 0 of 3 jobs done") for x in labels), labels
    assert any(x.startswith("Batch fan 9d8e7f: 2 of 3 jobs done") for x in labels), labels
    browser.js("(() => { for (let i = 0; i < 6; i++) window.krDemo.step(); window.__api.t1.refresh(); return 1; })()")
    browser.wait(f"{LABELS}.some(x => /1 batch not shown/.test(x))")
    assert len([x for x in browser.js(LABELS) if x.startswith("Batch ")]) == 3
    keep_shot(browser, "warroom-demo.png")
    browser.js("(() => { const r = window.__api.t1.rooms.get('warroom'); window.__api.t1.camera.zoomTo(r, 0); return 1; })()")
    browser.wait("document.getElementById('stage').classList.contains('zoomed')")
    keep_shot(browser, "warroom-room.png")
    browser.js("(() => { window.__api.t1.camera.reset(0); return 1; })()")
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => /not shown/.test(b.getAttribute('aria-label'))).click(); return 1; })()")
    browser.wait("document.querySelector('.kro-dialog') !== null")
    assert browser.js("document.querySelector('.kro-head').textContent").startswith("All batches (4)")
    assert browser.js("document.querySelectorAll('.kr-wr-list button').length") == 4
    assert console_errors(browser) == 0


def test_click_zooms_opens_the_panel_and_escape_resets_the_camera(browser, base):
    open_demo(browser, base, "#warroom=demo")
    wait_tables(browser, 3)
    click_logical(browser, ROOM_X + 40, ROOM_Y + 50)
    browser.wait("document.querySelector('.kro-dialog') !== null")
    assert browser.js("document.querySelector('.kro-head').textContent").startswith("Batch ")
    assert browser.js("document.querySelectorAll('.kr-wr-job').length") >= 2
    assert browser.wait("document.getElementById('stage').classList.contains('zoomed')")
    keep_shot(browser, "warroom-panel.png")
    browser.run("press", "Escape")
    assert browser.wait("document.querySelector('.kro-dialog') === null")
    assert browser.wait("!document.getElementById('stage').classList.contains('zoomed')")
    assert console_errors(browser) == 0


def test_keyboard_opens_a_table_and_open_job_opens_the_job_panel(browser, base):
    open_demo(browser, base, "#warroom=demo")
    wait_tables(browser, 3)
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => /^Batch /.test(b.getAttribute('aria-label'))).focus(); return 1; })()")
    browser.run("press", "Enter")
    browser.wait("document.querySelector('.kro-dialog') !== null")
    browser.js("(() => { document.querySelector('.kr-wr-job button').click(); return 1; })()")
    assert browser.wait("document.querySelector('.kro-dialog') === null")
    assert browser.wait("document.getElementById('panel').classList.contains('open')")


def test_batch_name_and_summary_are_shown_as_text_only(browser, base):
    open_demo(browser, base, "#warroom=demo")
    module_api(browser)
    wait_tables(browser, 3)
    evil = "<img src=x onerror=window.__pwn=1>"
    browser.js("(() => { window.krDemo.jobs.forEach(j => { if (j.batch === 'fan 4a1b2c') { j.summary = " + json.dumps(evil) + "; j.batch = " + json.dumps("fan <b>x</b>")
               + "; } }); window.__api.t1.refresh(); return 1; })()")
    browser.wait(f"{LABELS}.some(x => x.includes('fan <b>x</b>'))")
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => b.getAttribute('aria-label').includes('fan <b>x')).click(); return 1; })()")
    browser.wait("document.querySelector('.kro-dialog') !== null")
    assert browser.js("document.querySelectorAll('.kro-dialog img, .kro-dialog b').length") == 0
    assert browser.js("window.__pwn === undefined")
    assert "<img" in browser.js("document.querySelector('.kro-body').textContent")


def test_the_pref_switches_the_war_room_off_and_back_on(browser, base):
    open_demo(browser, base, "#warroom=demo")
    module_api(browser)
    wait_tables(browser, 3)
    browser.js("(() => { window.__api.t1.prefs.set('warroom', false); return 1; })()")
    browser.wait(f"{LABELS}.every(x => !/^Batch /.test(x)) && {LABELS}.some(x => /Turn it on/.test(x))")
    keep_shot(browser, "warroom-off.png")
    browser.js("(() => { window.__api.t1.prefs.set('warroom', true); return 1; })()")
    wait_tables(browser, 3)


def test_old_data_without_a_batch_field_leaves_only_the_other_batches(browser, base):
    open_demo(browser, base, "#warroom=demo")
    module_api(browser)
    wait_tables(browser, 3)
    browser.js("(() => { window.krDemo.jobs.forEach(j => { delete j.batch; }); window.__api.t1.refresh(); return 1; })()")
    labels = wait_tables(browser, 1)  # only the fixture batch of the "jobs" fixture is left
    assert labels[0].startswith("Batch fan 9d8e7f")
    keep_shot(browser, "warroom-one.png")
    assert console_errors(browser) == 0
