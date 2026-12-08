"""kr office module "celebrate" in Chromium: confetti and the alarm light from the demo fixture, the reduced motion banner, the pref.

Opt in with KR_BROWSER_TESTS=1 (see test_office_browser.py); KR_BROWSER_SHOTS=<folder> keeps pictures to look at.
"""

# ruff: noqa: F811
from __future__ import annotations

from test_office_browser import (  # noqa: F401
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pin_day,
    pytestmark,
    s3,
)

# Counts the pixels of the canvas inside a logical rectangle that are not one of the pixels of `ref` (a snapshot taken earlier)
SNAP = """(() => { const c = document.getElementById('cv'), k = c.width / 1400, x = c.getContext('2d');
  const r = %s; const d = x.getImageData(Math.round(r[0] * k), Math.round(r[1] * k), Math.round(r[2] * k), Math.round(r[3] * k)).data;
  return Array.from(d); })()"""
LAMP = "[1022, 11, 13, 12]"
OFFICE = "[0, 0, 800, 390]"


def reds(browser, rect) -> int:
    """How many pixels of the rectangle are strongly red (the alarm lamp)."""
    return browser.js("(() => { const d = " + SNAP % rect + "; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] > 180 && d[i + 1] < 90 && d[i + 2] < 90) n++; return n; })()")


def test_the_demo_fixture_shows_the_alarm_light_and_confetti(browser, base):
    open_demo(browser, base, "#celebrate=demo&still=1")
    pin_day(browser)
    browser.wait("krOffice.modules().find(m => m.name === 'celebrate').state === 'ok'")
    assert browser.js("krOffice.api('celebrate').regions.list().some(r => r.id === 'celebrate-alarm')")
    browser.run("--raw", "eval", "() => new Promise(r => setTimeout(r, 600))")
    assert reds(browser, LAMP) > 4  # #still=1 keeps the lamp lit for the picture
    assert reds(browser, "[290, 371, 112, 17]") > 5  # the banner's red title
    keep_shot(browser, "celebrate-still.png")
    assert console_errors(browser) == 0


def test_the_lamp_flashes_and_a_failed_job_rings_it_and_a_finished_flow_cheers(browser, base):
    open_demo(browser, base, "#celebrate=fixture")
    pin_day(browser)
    browser.wait("krDemo.celebrate('fail')")
    browser.js("(() => { krOffice.api('celebrate').refresh(); return 1; })()")
    browser.wait("krOffice.api('celebrate').regions.list().some(r => r.id === 'celebrate-alarm')")
    assert "fan batch fan bad123 failed" in browser.js("document.querySelector('.kr-celebrate-live').textContent")
    seen = {reds(browser, LAMP) > 4 for _ in range(12)}
    assert seen == {True, False}  # it flashes
    browser.js("(() => { krDemo.celebrate('flow'); krOffice.api('celebrate').refresh(); return 1; })()")
    browser.wait("/integrated/.test(document.querySelector('.kr-celebrate-live').textContent)")
    browser.run("--raw", "eval", "() => new Promise(r => setTimeout(r, 900))")
    keep_shot(browser, "celebrate-confetti.png")
    assert console_errors(browser) == 0


def test_reduced_motion_shows_a_static_banner_and_a_lit_lamp(browser, base):
    open_demo(browser, base, "#celebrate=fixture")
    browser.run("set-reduced-motion", "reduce")
    browser.js("(() => { window.dispatchEvent(new Event('resize')); return 1; })()")
    pin_day(browser)
    browser.wait("krOffice.api('celebrate').reduced()")
    browser.js("(() => { krDemo.celebrate('fail'); krDemo.celebrate('fan'); krOffice.api('celebrate').refresh(); return 1; })()")
    browser.wait("krOffice.api('celebrate').regions.list().some(r => r.id === 'celebrate-alarm')")
    browser.run("--raw", "eval", "() => new Promise(r => setTimeout(r, 600))")
    browser.wait("/all done/.test(document.querySelector('.kr-celebrate-live').textContent)")
    browser.run("--raw", "eval", "() => new Promise(r => setTimeout(r, 300))")
    assert reds(browser, "[290, 371, 112, 17]") > 5  # the static banner
    lit = [reds(browser, LAMP) for _ in range(4)]
    assert min(lit) > 4  # lit and not flashing
    keep_shot(browser, "celebrate-reduced.png")
    browser.run("set-reduced-motion", "no-preference")
    assert console_errors(browser) == 0


def test_the_pref_turns_it_off_and_the_off_flag_switches_the_module_off(browser, base):
    open_demo(browser, base, "#celebrate=demo&still=1")
    browser.js("(() => { krOffice.api('celebrate').prefs.set('celebrate', false); return 1; })()")
    browser.wait("!krOffice.api('celebrate').regions.list().some(r => r.id === 'celebrate-alarm')")
    open_demo(browser, base, "#off=celebrate")
    assert browser.js("krOffice.modules().find(m => m.name === 'celebrate').state") == "off"
    assert console_errors(browser) == 0
