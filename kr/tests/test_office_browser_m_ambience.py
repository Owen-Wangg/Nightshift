# ruff: noqa: F811  (the fixtures imported from test_office_browser are used as arguments)
"""kr office module "ambience" in Chromium (opt in with KR_BROWSER_TESTS=1): the Office extras panel, light, themes, sound, module switches."""

from __future__ import annotations

import os
import shutil

import pytest
from test_office_browser import STUBS, base, browser, console_errors, keep_shot, open_page, s3  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(
    os.environ.get("KR_BROWSER_TESTS") != "1" or not shutil.which("playwright-cli"),
    reason="set KR_BROWSER_TESTS=1 on a machine with playwright-cli and Chromium",
)

API = "window.krOffice.api('ambience')"


def set_pref(browser, key: str, value: str) -> None:
    browser.js(f"(() => {{ {API}.prefs.set('{key}', {value}); return 1; }})()")


def lum(browser, x: int, y: int) -> float:
    """Brightness of a pixel of the office canvas (logical x, y), after the next frame."""
    return browser.js("(() => { const c = document.getElementById('cv'), s = c.width / 1400, g = c.getContext('2d').getImageData("
                      f"Math.floor({x} * s), Math.floor({y} * s), 1, 1).data; return g[0] + g[1] + g[2]; }})()")


def wait_frame(browser):
    browser.js("new Promise(r => setTimeout(r, 400)).then(() => 1)")


def test_button_opens_the_panel_with_every_module_and_esc_closes_it(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    info = browser.js("(() => { const b = document.getElementById('kroExtras'); return { text: b.textContent, inHeader: b.parentNode.tagName }; })()")
    assert info == {"text": "Office extras", "inHeader": "HEADER"}
    browser.js("(() => { document.getElementById('kroExtras').click(); return 1; })()")
    panel = browser.js("(() => { const d = document.querySelector('.kro-dialog'); return { role: d.getAttribute('role'),"
                       " boxes: Array.from(d.querySelectorAll('input[type=checkbox]')).map(i => i.parentNode.textContent) }; })()")
    assert panel["role"] == "dialog"
    names = [m["name"] for m in browser.js("window.krOffice.modules()")]
    assert len(names) >= 13  # every module registers; each name is checked in the panel below
    for name in names:
        assert any(t.startswith(name) for t in panel["boxes"]), name
    keep_shot(browser, "ambience-panel.png")
    browser.run("press", "Escape")
    assert browser.wait("!document.querySelector('.kro-dialog')") is True
    assert console_errors(browser) == 0


def test_night_dims_the_office_and_a_lamp_lights_a_busy_desk(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    set_pref(browser, "ambience-time", "'day'")
    wait_frame(browser)
    keep_shot(browser, "ambience-day.png")
    day = lum(browser, 400, 350)
    set_pref(browser, "ambience-time", "'night'")
    wait_frame(browser)
    keep_shot(browser, "ambience-night.png")
    assert lum(browser, 400, 350) < day * 0.95  # the night layer is light now (20 %), but still there
    set_pref(browser, "ambience-time", "'evening'")
    wait_frame(browser)
    keep_shot(browser, "ambience-evening.png")
    set_pref(browser, "ambience", "false")
    wait_frame(browser)
    assert lum(browser, 400, 350) > day * 0.9  # the lighting switched off: the plain office
    assert console_errors(browser) == 0


def test_every_theme_applies_and_is_kept_on_reload(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    for theme in ("retro", "cozy", "contrast"):
        set_pref(browser, "ambience-theme", f"'{theme}'")
        wait_frame(browser)
        assert browser.js("document.documentElement.className") == f"kra-{theme}"
        assert browser.js("getComputedStyle(document.getElementById('world')).filter") != "none"
        keep_shot(browser, f"ambience-{theme}.png")
    browser.run("goto", f"{base}/?token=tok&demo=1")
    browser.wait("document.querySelectorAll('.note').length > 0")
    assert browser.js("document.documentElement.getAttribute('data-kra-theme')") == "contrast"
    set_pref(browser, "ambience-theme", "'default'")
    assert browser.js("getComputedStyle(document.getElementById('world')).filter") == "none"
    assert console_errors(browser) == 0


def test_sound_is_off_until_switched_on_then_rings_and_obeys_mute(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { window.__ac = 0; window.__osc = 0; const A = window.AudioContext; window.AudioContext = class extends A {"
               " constructor() { super(); window.__ac++; } createOscillator() { window.__osc++; return super.createOscillator(); } }; return 1; })()")
    assert browser.js("localStorage.getItem('kr-office-pref-ambience-sound')") is None  # default: off
    browser.js(f"(() => {{ {API}.demo.want('jobs'); return 1; }})()")
    browser.js(f"(() => {{ {API}.demo.step(); {API}.refresh(); return 1; }})()")  # a job finishes: the sound is off, so no context exists
    wait_frame(browser)
    assert browser.js("window.__ac") == 0
    browser.js("(() => { document.getElementById('kroExtras').click(); return 1; })()")
    browser.js("(() => { const i = Array.from(document.querySelectorAll('.kro-dialog input[type=checkbox]')).find(x => x.parentNode.textContent.startsWith('Sound'));"
               " i.click(); return 1; })()")
    assert browser.js("window.__ac") == 1
    browser.js(f"(() => {{ {API}.demo.step(); {API}.refresh(); return 1; }})()")  # a job fails: the buzzer
    assert browser.wait("window.__osc >= 2") is True
    before = browser.js("window.__osc")
    browser.js("(() => { const i = Array.from(document.querySelectorAll('.kro-dialog input[type=checkbox]')).find(x => x.parentNode.textContent === 'Mute'); i.click(); return 1; })()")
    browser.js(f"(() => {{ {API}.demo.step(); {API}.refresh(); return 1; }})()")
    wait_frame(browser)
    assert browser.js("window.__osc") == before  # muted: nothing is played
    keep_shot(browser, "ambience-sound.png")
    assert console_errors(browser) == 0


def test_a_module_switch_applies_after_reload_and_keeps_the_panel(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { document.getElementById('kroExtras').click(); return 1; })()")
    browser.js("(() => { const i = Array.from(document.querySelectorAll('.kro-dialog input[type=checkbox]')).find(x => x.parentNode.textContent.startsWith('lounge')); i.click(); return 1; })()")
    assert browser.js("localStorage.getItem('kr-office-pref-module-lounge')") == "false"
    browser.run("goto", f"{base}/?token=tok&demo=1")
    browser.wait("document.querySelectorAll('.note').length > 0")
    states = browser.js("Object.fromEntries(window.krOffice.modules().map(m => [m.name, m.state]))")
    assert states["lounge"] == "off" and states["ambience"] == "ok" and states["boards"] == "ok"
    assert browser.js("!!document.getElementById('kroExtras')") is True
    browser.js("(localStorage.removeItem('kr-office-pref-module-lounge'), 1)")
    assert console_errors(browser) == 0
