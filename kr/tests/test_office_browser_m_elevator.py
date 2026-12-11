"""kr office module "elevator" in Chromium: floors per session, a ride, the copy-only panel (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
    wait_frame,
)

__all__ = ["base", "browser", "pytestmark", "s3"]

ROOM = "krOffice.api('elevator').rooms.get('elevator')"


WANT = "(() => { const a = krOffice.api('elevator'); a.demo.want('session'); a.refresh(); return 1; })()"
SESSIONS_READ = "krOffice.api('elevator').session() && krOffice.api('elevator').session().sessions.length === 3"


def test_elevator_shows_three_floors_inside_its_room(browser, base):
    open_demo(browser, base, "#still=1&debug=rooms")
    browser.js(WANT)
    browser.wait(SESSIONS_READ)
    wait_frame(browser, 5)
    keep_shot(browser, "elevator-demo.png")
    browser.js("(() => { krOffice.api('elevator').camera.zoomTo({ x: 1208, y: 260, w: 184, h: 116 }, 0); return 1; })()")
    wait_frame(browser, 5)
    keep_shot(browser, "elevator-zoom.png")
    browser.js("(() => { krOffice.api('elevator').camera.reset(0); return 1; })()")
    assert browser.js("krOffice.modules().find(m => m.name === 'elevator').state") == "ok"
    room = browser.js(ROOM)
    assert (room["x"], room["y"], room["w"], room["h"]) == (1208, 260, 184, 116)
    regions = browser.js("krOffice.api('elevator').regions.list()")
    assert [r["id"] for r in regions] == ["elevator"]
    r = regions[0]
    assert r["x"] >= room["x"] and r["y"] >= room["y"] and r["x"] + r["w"] <= room["x"] + room["w"] and r["y"] + r["h"] <= room["y"] + room["h"]
    assert "3 sessions" in browser.js("document.querySelector('#regions button[aria-label^=\"Elevator\"]').getAttribute('aria-label')")
    assert console_errors(browser) == 0


def test_click_lists_sessions_and_only_copies_the_stop_command(browser, base):
    open_demo(browser, base)
    browser.js(WANT)
    browser.wait(SESSIONS_READ)
    browser.js("(() => { const b = document.querySelector('#regions button[aria-label^=\"Elevator\"]'); b.focus(); b.click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    keep_shot(browser, "elevator-panel.png")
    text = browser.js("document.querySelector('.kro-dialog').textContent")
    assert "probably alive" in text and "probably ended" in text and "current session" in text
    cmds = browser.js("Array.from(document.querySelectorAll('.kro-dialog code')).map(c => c.textContent)")
    assert len(cmds) == 3 and all(c.startswith("kr stop --session ") for c in cmds)
    assert browser.js("document.querySelectorAll('.kro-dialog button').length >= 3")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog')")


def test_a_job_on_another_session_rides_the_elevator(browser, base):
    open_demo(browser, base)
    browser.js(WANT)
    browser.wait(SESSIONS_READ)
    browser.js("(() => { const a = krOffice.api('elevator'); a.demo.step(); a.refresh(); return 1; })()")  # job e3c3 (session e2) finishes
    browser.wait("krOffice.api('elevator').jobs().some(j => j.short === 'e3c3' && j.state === 'finished')")
    browser.wait("document.querySelector(\"#regions button[aria-label^=Elevator]\") !== null")
    wait_frame(browser, 180)
    keep_shot(browser, "elevator-ride.png")
    browser.js("(() => { const b = document.querySelector('#regions button[aria-label^=\"Elevator\"]'); b.click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    txt = browser.js("document.querySelector('.kro-dialog').textContent")
    assert "on floor 2" in txt, txt[-300:]
    assert console_errors(browser) == 0


def test_off_flag_switches_the_module_off(browser, base):
    open_demo(browser, base, "#off=elevator")
    assert browser.js("krOffice.modules().find(m => m.name === 'elevator').state") == "off"
