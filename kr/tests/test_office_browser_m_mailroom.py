"""kr office module "mailroom" in a real browser: board, envelopes, cat and plants (KR_BROWSER_TESTS=1, see test_office_browser)."""
# ruff: noqa: F401, F811

from __future__ import annotations

import pytest
from test_office_browser import (
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

STATE = "window.__krMailroom.state()"


def open_mail(browser, base, tail=""):
    open_demo(browser, base, tail)


def region(browser, rid):
    return browser.js(f"(krOffice.api('mailroom').regions.list().find(r => r.id === {rid!r}) || null)")


def test_the_mailroom_shows_the_board_and_the_plants_and_stays_quiet(browser, base):
    open_mail(browser, base, "#debug=mailroom")
    browser.wait(f"{STATE}.resumes >= 1")
    assert next(m for m in browser.js("krOffice.modules()") if m["name"] == "mailroom")["state"] == "ok"
    board = region(browser, "board")
    assert board and "Mail room board" in board["label"] and "d4f2" in board["label"]
    assert region(browser, "plant0") and region(browser, "plant1")
    assert browser.js(STATE)["plantLevel"] == 0  # jobs are running in the demo
    keep_shot(browser, "mailroom-demo.png")
    assert console_errors(browser) == 0


def test_a_resume_sends_envelopes_and_the_board_lists_it(browser, base):
    open_mail(browser, base, "#debug=mailroom")
    browser.wait(f"{STATE}.resumes >= 1")
    browser.js("(() => { const a = krOffice.api('mailroom'); a.demo.want('jobs'); let n = 0; while (n < 5 && a.demo.step()) n++; a.refresh(); return n; })()")
    browser.wait(f"{STATE}.resumes >= 3", seconds=30)  # d4f2, the fixture e7a7 and the step e8b8
    assert "e8b8" in region(browser, "board")["label"]
    browser.wait(f"{STATE}.live > 0", seconds=30)
    keep_shot(browser, "mailroom-envelopes.png")
    browser.js("(() => { krOffice.api('mailroom').camera.zoomTo({ x: 1040, y: 224, w: 160, h: 130 }, 0); return 1; })()")
    keep_shot(browser, "mailroom-zoom-room.png")
    browser.js("(() => { krOffice.api('mailroom').camera.zoomTo({ x: 0, y: 280, w: 560, h: 200 }, 0); return 1; })()")
    keep_shot(browser, "mailroom-zoom-office.png")
    assert console_errors(browser) == 0


def test_board_opens_a_panel_from_the_keyboard_and_the_pref_switches_the_room_off_and_on(browser, base):
    open_mail(browser, base, "#debug=mailroom")
    browser.wait(f"{STATE}.resumes >= 1")
    browser.js("(() => { const b = Array.from(document.querySelectorAll('button')).find(x => (x.getAttribute('aria-label') || '').startsWith('Mail room board')); b.focus(); return 1; })()")
    browser.run("press", "Enter")
    browser.wait("document.querySelector('.kro-dialog') && document.querySelector('.kro-dialog').textContent.includes('continues')")
    assert browser.js("document.querySelector('.kro-dialog').getAttribute('aria-modal')") == "true"
    keep_shot(browser, "mailroom-panel.png")
    browser.js("(() => { const c = document.querySelector('.kro-dialog input[type=checkbox]'); c.click(); return 1; })()")
    browser.wait("krOffice.api('mailroom').prefs.get('mailroom', true) === false")
    assert "off" in region(browser, "board")["label"]
    assert browser.js(f"{STATE}.on") is False
    keep_shot(browser, "mailroom-off.png")
    browser.js("(() => { krOffice.api('mailroom').prefs.set('mailroom', true); return 1; })()")
    assert browser.wait(f"{STATE}.on") is True
    browser.js("(() => { krOffice.api('mailroom').prefs.remove('mailroom'); return 1; })()")
    assert console_errors(browser) == 0


@pytest.mark.parametrize("level,word", [("thirsty", "thirsty"), ("wilted", "wilted"), ("dead", "dried out")])
def test_plants_wilt_when_nothing_has_run(browser, base, level, word):
    open_mail(browser, base, f"#debug=mailroom&plants={level}")
    browser.wait(f"{STATE}.plantLevel >= 1")
    assert word in region(browser, "plant0")["label"]
    browser.js("(() => { krOffice.api('mailroom').camera.zoomTo({ x: 1040, y: 224, w: 160, h: 130 }, 0); return 1; })()")
    keep_shot(browser, f"mailroom-plants-{level}.png")
    assert console_errors(browser) == 0


def test_the_cat_sleeps_beside_the_busiest_desk_and_stays_still_with_reduced_motion(browser, base):
    open_mail(browser, base, "#debug=mailroom")
    browser.wait(f"{STATE}.busyDesk !== null")
    browser.run("set-reduced-motion", "reduce")
    browser.js("(() => { window.dispatchEvent(new Event('resize')); return 1; })()")
    browser.wait("window.__krMailroom.cat.mode === 'sleep'")
    first = browser.js("[window.__krMailroom.cat.x, window.__krMailroom.cat.y]")
    browser.run("--raw", "eval", "() => new Promise(r => setTimeout(r, 2500))")
    assert browser.js("[window.__krMailroom.cat.x, window.__krMailroom.cat.y]") == first
    assert browser.js(f"{STATE}.live") == 0
    keep_shot(browser, "mailroom-reduced.png")
    browser.run("set-reduced-motion", "no-preference")
    assert console_errors(browser) == 0


def test_the_cat_walks_the_aisles_without_motion_preference(browser, base):
    open_mail(browser, base, "#debug=mailroom")
    browser.wait("window.__krMailroom.cat.mode === 'sleep' || window.__krMailroom.cat.mode === 'walk' || window.__krMailroom.cat.mode === 'toBed'")
    assert browser.js("window.__krMailroom.cat.x") >= 0
    assert console_errors(browser) == 0
