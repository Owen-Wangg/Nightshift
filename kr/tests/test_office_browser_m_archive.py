# ruff: noqa: F811
"""The archive basement of kr office in Chromium: boxes by day, a day panel, a job opens (opt in with KR_BROWSER_TESTS=1)."""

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

BOXES = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => /^Archive box/.test(l))"
ROOM = {"x": 1208, "y": 138, "w": 184, "h": 114}


def test_boxes_are_in_the_room_and_the_load_note_is_drawn(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BOXES}.length >= 4")
    labels = browser.js(BOXES)
    assert any(label.startswith("Archive box Dec 2: 2 jobs, 1 failed") for label in labels)
    for r in browser.js("krOffice.api('archive').regions.list()"):
        assert ROOM["x"] <= r["x"] and ROOM["y"] <= r["y"] and r["x"] + r["w"] <= ROOM["x"] + ROOM["w"] and r["y"] + r["h"] <= ROOM["y"] + ROOM["h"], r
    browser.js("(() => { krOffice.api('archive').camera.zoomTo({ x: 1200, y: 130, w: 200, h: 130 }, 0); return 1; })()")
    time.sleep(0.8)
    keep_shot(browser, "archive-room.png")
    browser.js("(() => { krOffice.api('archive').camera.reset(0); return 1; })()")
    assert console_errors(browser) == 0


def test_a_box_lists_the_day_and_a_job_opens_in_the_job_panel(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BOXES}.length >= 4")
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Archive box Dec 2')); b.focus(); b.click(); return 1; })()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    assert "Archive: Dec 2 2026" in text and "Add a CloudWatch alarm" in text and "jobs loaded" in text
    keep_shot(browser, "archive-panel.png")
    browser.js("(() => { document.querySelector('.kro-dialog .ka-list button').click(); return 1; })()")
    browser.wait("!document.querySelector('.kro-dialog') && location.hash.indexOf('j20261202') >= 0 || !!document.querySelector('#panel:not([hidden])')")
    keep_shot(browser, "archive-job.png")
    assert console_errors(browser) == 0


def test_off_switches_the_module_off(browser, base):
    open_demo(browser, base, "#still=1&off=archive")
    time.sleep(0.5)
    assert browser.js("krOffice.modules().find(m => m.name === 'archive').state") == "off"
    assert browser.js(f"{BOXES}.length") == 0
