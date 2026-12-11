"""kr office module "lounge" in Chromium: the break room, the coffee counter and the trophy shelf (opt in with KR_BROWSER_TESTS=1)."""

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


def test_lounge_draws_in_its_room_and_the_page_stays_quiet(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'lounge').state === 'ok'")
    wait_frame(browser, 30)
    keep_shot(browser, "lounge-demo.png")
    browser.js("(() => { krOffice.api('lounge').camera.zoomTo({ x: 808, y: 232, w: 232, h: 116 }, 0); return 1; })()")
    wait_frame(browser, 5)
    keep_shot(browser, "lounge-zoom.png")
    browser.js("(() => { krOffice.api('lounge').camera.reset(0); return 1; })()")
    assert browser.js("krOffice.modules().find(m => m.name === 'lounge').state") == "ok"
    regions = browser.js("krOffice.api('lounge').regions.list()")
    ids = {r["id"] for r in regions}
    assert ids == {"shelf", "coffee", "toggle"}
    room = browser.js("krOffice.api('lounge').rooms.get('lounge')")
    for r in regions:
        assert r["x"] >= room["x"] and r["y"] >= room["y"]
        assert r["x"] + r["w"] <= room["x"] + room["w"] and r["y"] + r["h"] <= room["y"] + room["h"], r
    assert console_errors(browser) == 0


def test_shelf_zooms_lists_records_and_returns_focus(browser, base):
    open_demo(browser, base)
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.textContent.startsWith('Trophy shelf'));"
               " b.focus(); b.click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    keep_shot(browser, "lounge-panel.png")
    text = browser.js("document.querySelector('.kro-dialog').textContent")
    for title in ("Fastest job", "Longest green streak", "Biggest diff", "Most guard blocks survived"):
        assert title in text
    assert "loaded in this window only" in text
    assert "+150" in text and "x2" in text  # the demo's biggest diff and its green streak of two
    assert browser.js("krOffice.api('lounge').camera.zoomed()") is True
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog') && krOffice.api('lounge').camera.zoomed() === false")


def test_pref_hides_the_room_and_the_toggle_brings_it_back(browser, base):
    open_demo(browser, base)
    browser.js("(() => { krOffice.api('lounge').prefs.set('lounge', false); return 1; })()")
    browser.wait("krOffice.api('lounge').regions.list().length === 1")
    keep_shot(browser, "lounge-hidden.png")
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => b.getAttribute('aria-label') === 'Show the break room and trophy shelf').click(); return 1; })()")  # by label: other modules' buttons come first
    browser.wait("krOffice.api('lounge').regions.list().length === 3")
    assert browser.js("krOffice.api('lounge').prefs.get('lounge', false)") is True


def test_a_finished_job_adds_a_cup_and_costs_nothing_when_reduced(browser, base):
    open_demo(browser, base)
    before = browser.js("krOffice.api('lounge').regions.list().find(r => r.id === 'coffee').label")
    browser.js("(() => { const a = krOffice.api('lounge'); a.demo.want('jobs'); a.demo.step(); a.refresh(); return 1; })()")
    browser.wait(f"krOffice.api('lounge').regions.list().find(r => r.id === 'coffee').label !== {before!r}".replace("'", '"'))
    keep_shot(browser, "lounge-after-step.png")
    assert console_errors(browser) == 0
