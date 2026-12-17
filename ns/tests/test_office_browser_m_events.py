"""The events module in Chromium: effects from the demo script, the switch and a quiet console (opt in: NS_BROWSER_TESTS=1)."""

from __future__ import annotations

import time

import test_office_browser as tob
from test_office_browser import console_errors, keep_shot, module_api, open_demo, pytestmark  # noqa: F401

s3, base, browser = tob.s3, tob.base, tob.browser  # the fixtures of the office browser tests

FX = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => /open it$/.test(l))"


def prepare(browser, base):
    open_demo(browser, base, "&ttl=100000")
    module_api(browser)
    browser.js("(() => { window.__api.t1.demo.want('jobs'); window.__api.t1.refresh(); return 1; })()")
    browser.wait("window.__api.t1.jobs().length > 25")


def step(browser):
    browser.js("(() => { window.__api.t1.demo.step(); window.__api.t1.refresh(); return 1; })()")


def test_each_scripted_event_shows_an_effect_with_a_keyboard_button(browser, base):
    prepare(browser, base)
    step(browser)  # a job finishes: no confetti and no "Yay!", so no effect and no button
    time.sleep(1.0)
    assert browser.js(FX + ".filter(l => /finished/.test(l)).length") == 0
    for index, (word, shot) in enumerate([("failed", "bad"), ("was blocked", "block")]):
        step(browser)
        browser.wait(f"{FX}.some(l => l.includes({word!r}))")
        keep_shot(browser, f"events-{index}-{shot}.png")
    step(browser)  # a job goes stale: a lasting mood, no button
    step(browser)  # a resumed job starts: a wave
    browser.wait(f"{FX}.some(l => l.includes('was resumed'))")
    keep_shot(browser, "events-4-wave.png")
    assert browser.js(FX + ".length") <= 8
    assert console_errors(browser) == 0


def test_switch_turns_effects_off_and_back_on(browser, base):
    prepare(browser, base)
    assert browser.js("document.querySelector('#regions button[aria-label^=\"Event effects are on\"]') !== null")
    browser.js(
        "(() => { document.querySelector('#regions button[aria-label^=\"Event effects are on\"]').click(); return 1; })()"
    )
    browser.wait("document.querySelector('#regions button[aria-label^=\"Event effects are off\"]') !== null")
    step(browser)
    time.sleep(1.5)
    assert browser.js(FX + ".length") == 0
    keep_shot(browser, "events-switch-off.png")
    browser.js("(() => { window.__api.t1.prefs.set('events', true); return 1; })()")
    assert browser.js("window.__api.t1.prefs.get('events', true)") is True
    assert console_errors(browser) == 0


def test_late_heartbeat_and_stale_job_leave_the_page_quiet(browser, base):
    prepare(browser, base)
    browser.js(
        "(() => { const j = window.nsDemo.jobs.find(x => x.state === 'running' && x.activity === 'tool'); j.beat_age = 70; window.__api.t1.refresh(); return 1; })()"
    )
    step(browser)
    step(browser)
    step(browser)
    step(browser)  # the fourth step makes a job stale
    browser.js("(() => { window.__api.t1.refresh(); return 1; })()")
    browser.wait("window.__api.t1.jobs().some(j => j.state === 'stale')")
    keep_shot(browser, "events-moods.png")
    assert console_errors(browser) == 0
