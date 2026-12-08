# ruff: noqa: F811
"""kr office module "weather" in Chromium (opt in with KR_BROWSER_TESTS=1): the windows show the sky, the sills, the panel and the prefs."""

from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pin_day,
    pytestmark,
    s3,
)

API = "krOffice.api('weather')"
BUTTONS = "Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => /^Weather in the/.test(l))"


def px(browser, x: int, y: int) -> list[int]:
    """The colour of a pixel of the office canvas at logical (x, y)."""
    return browser.js("(() => { const c = document.getElementById('cv'), s = c.width / 1400, g = c.getContext('2d').getImageData("
                      f"Math.floor({x} * s), Math.floor({y} * s), 1, 1).data; return [g[0], g[1], g[2]]; }})()")


def look(browser, sky: str, season: str, hour: str = "day") -> None:
    browser.js(f"(() => {{ const p = {API}.prefs; p.set('weather-sky', '{sky}'); p.set('weather-season', '{season}'); krOffice.api('ambience').prefs.set('ambience-time', '{hour}'); return 1; }})()")
    time.sleep(0.5)


def zoom(browser, rect: str) -> None:
    browser.js(f"(() => {{ {API}.camera.zoomTo({rect}, 0); return 1; }})()")
    time.sleep(0.6)


def test_demo_shows_snow_in_both_windows_with_buttons(browser, base):
    open_demo(browser, base, "#still=1")
    pin_day(browser)
    browser.wait(f"{BUTTONS}.length === 2")
    labels = browser.js(BUTTONS)
    assert labels == ["Weather in the CEO window: winter, snowy day", "Weather in the break room window: winter, snowy day"]
    # the snow cap on the sill is white, the pane is grey sky
    assert px(browser, 125, 70)[0] > 200
    assert px(browser, 920, 158)[0] > 200
    zoom(browser, "{ x: 90, y: 36, w: 90, h: 50 }")
    keep_shot(browser, "weather-ceo-snow.png")
    browser.js(f"(() => {{ {API}.camera.reset(0); return 1; }})()")
    zoom(browser, "{ x: 880, y: 130, w: 90, h: 50 }")
    keep_shot(browser, "weather-lounge-snow.png")
    browser.js(f"(() => {{ {API}.camera.reset(0); return 1; }})()")
    assert console_errors(browser) == 0


def test_every_look_draws_without_errors_and_the_night_is_dark(browser, base):
    open_demo(browser, base, "#still=1")
    pin_day(browser)
    look(browser, "sun", "summer")
    day = sum(px(browser, 122, 50))
    zoom(browser, "{ x: 90, y: 36, w: 90, h: 50 }")
    keep_shot(browser, "weather-summer-sun.png")
    browser.js(f"(() => {{ {API}.camera.reset(0); return 1; }})()")
    for sky, season in (("rain", "autumn"), ("clouds", "spring"), ("snow", "winter")):
        look(browser, sky, season)
        zoom(browser, "{ x: 90, y: 36, w: 90, h: 50 }")
        keep_shot(browser, f"weather-{season}-{sky}.png")
        browser.js(f"(() => {{ {API}.camera.reset(0); return 1; }})()")
    look(browser, "sun", "summer", "night")
    assert sum(px(browser, 122, 50)) < day * 0.6
    zoom(browser, "{ x: 90, y: 36, w: 90, h: 50 }")
    keep_shot(browser, "weather-night.png")
    browser.js(f"(() => {{ {API}.camera.reset(0); return 1; }})()")
    look(browser, "rain", "autumn", "night")
    keep_shot(browser, "weather-night-rain.png")
    assert console_errors(browser) == 0


def test_click_opens_the_panel_and_the_selects_set_the_prefs(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{BUTTONS}.length === 2")
    browser.js("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label').startsWith('Weather in the CEO')); b.focus(); b.click(); return 1; })()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d && d.textContent; })()")
    assert "No weather service is called" in text and "winter, snowy" in text
    browser.js("(() => { const s = document.querySelector('.kro-dialog select[aria-label=Sky]'); s.value = 'rain'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait("Array.from(document.querySelectorAll('#regions button')).some(b => /rainy/.test(b.getAttribute('aria-label')))")
    keep_shot(browser, "weather-panel.png")
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog')")
    browser.js(f"(() => {{ {API}.prefs.remove('weather-sky'); return 1; }})()")
    assert console_errors(browser) == 0


def test_pref_off_and_off_flag(browser, base):
    open_demo(browser, base, "#still=1")
    browser.js(f"(() => {{ {API}.prefs.set('weather', false); return 1; }})()")
    browser.wait(f"{BUTTONS}.length === 0")
    browser.js(f"(() => {{ {API}.prefs.remove('weather'); return 1; }})()")
    browser.wait(f"{BUTTONS}.length === 2")
    open_demo(browser, base, "#off=weather")
    assert browser.js("krOffice.modules().find(m => m.name === 'weather').state") == "off"
    assert browser.js(f"({BUTTONS}).length") == 0
    assert console_errors(browser) == 0


def test_weather_stays_off_desks_and_props(browser, base):
    open_demo(browser, base, "#still=1&debug=rooms")
    browser.wait(f"{BUTTONS}.length === 2")
    regions = browser.js(f"{API}.regions.list().filter(r => r.id.startsWith('window-'))")
    assert len(regions) == 2
    for r in regions:
        assert r["h"] <= 28 and r["w"] <= 44, r  # a window and its sill, nothing larger
    keep_shot(browser, "weather-rooms.png")
    assert console_errors(browser) == 0
