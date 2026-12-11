"""kr office module "share" in Chromium: the dialog, a PNG and a GIF saved from the demo office, party mode and the lights.

Opt in with KR_BROWSER_TESTS=1 (see test_office_browser.py); KR_BROWSER_SHOTS=<folder> keeps pictures to look at.
"""

# ruff: noqa: F811
from __future__ import annotations

import json

from test_office_browser import (  # noqa: F401
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pin_day,
    pytestmark,
    s3,
    wait_frame,
)

KEEP_DOWNLOADS = """(() => { window.__saved = []; const o = URL.createObjectURL.bind(URL);
  URL.createObjectURL = b => { window.__blob = b; return o(b); };
  HTMLAnchorElement.prototype.click = function () { window.__saved.push({ name: this.download, type: window.__blob && window.__blob.type }); };
  return 1; })()"""

# The first 24 bytes of the last saved blob and its size, read back as numbers
READ_BLOB = """(async () => { const b = window.__blob; const u = new Uint8Array(await b.slice(0, 32).arrayBuffer());
  window.__head = Array.from(u); window.__size = b.size; return 1; })()"""


def press_code(browser, keys=("ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a")):
    browser.js("(() => { " + json.dumps(list(keys)) + ".forEach(k => document.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }))); return 1; })()")


def strip_sum(browser) -> int:
    """A checksum of the dance floor strip of the canvas, to see whether something was drawn there."""
    return browser.js("(() => { const c = document.getElementById('cv'), k = c.width / 1400, x = c.getContext('2d');"
                      " const d = x.getImageData(Math.round(44 * k), Math.round(350 * k), Math.round(560 * k), Math.round(36 * k)).data;"
                      " let s = 0; for (let i = 0; i < d.length; i += 4) s = (s * 31 + d[i] + d[i + 1] * 3 + d[i + 2] * 7) % 1000000007; return s; })()")


def test_share_button_opens_a_dialog_and_saves_a_png_with_a_caption(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'share').state === 'ok'")
    browser.js(KEEP_DOWNLOADS)
    assert browser.js("document.getElementById('bShare').textContent") == "share"
    browser.js("(() => { document.getElementById('bShare').focus(); return 1; })()")
    browser.run("press", "Enter")  # the keyboard opens it
    browser.wait("!!document.querySelector('.kro-dialog')")
    assert browser.js("document.activeElement.closest('.kro-dialog') !== null")  # focus is inside the dialog
    shown = browser.js("Array.from(document.querySelectorAll('.kro-dialog button')).map(b => b.textContent)")
    assert shown == ["close", "save PNG", "record GIF (5 s)"]
    keep_shot(browser, "share-dialog.png")
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-dialog button')).find(b => b.textContent === 'save PNG').click(); return 1; })()")
    browser.wait("window.__saved.length === 1")
    saved = browser.js("window.__saved[0]")
    assert saved["name"].startswith("kr-office-") and saved["name"].endswith(".png") and saved["type"] == "image/png"
    browser.js(READ_BLOB)
    assert browser.wait("window.__head")[:8] == [137, 80, 78, 71, 13, 10, 26, 10]
    width, height = browser.js("(() => { const h = window.__head; const v = (i) => h[i] * 16777216 + (h[i + 1] << 16) + (h[i + 2] << 8) + h[i + 3];"
                               " return [v(16), v(20)]; })()")
    canvas = browser.js("[document.getElementById('cv').width, document.getElementById('cv').height]")
    assert width == canvas[0] and height > canvas[1]  # the caption strip is added under the canvas
    status = browser.js("document.querySelector('.kro-share .st').textContent")
    assert "Caption: kr office - " in status and " running" in status
    assert "token" not in status.lower() and "http" not in status.lower()
    # Escape closes the dialog and the focus returns to the button
    browser.run("press", "Escape")
    browser.wait("!document.querySelector('.kro-dialog') && document.activeElement.id === 'bShare'")
    assert console_errors(browser) == 0


def test_gif_records_the_canvas_and_saves_a_gif(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'share').state === 'ok'")
    browser.js(KEEP_DOWNLOADS)
    browser.js("(() => { document.getElementById('bShare').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-dialog button')).find(b => b.textContent.startsWith('record GIF')).click(); return 1; })()")
    browser.wait("!document.querySelector('.kro-dialog') && document.getElementById('bShare').textContent.startsWith('stop')")
    browser.wait("window.__saved.length === 1", seconds=30)
    assert browser.js("window.__saved[0].name").endswith(".gif")
    browser.js(READ_BLOB)
    head = browser.wait("window.__head")
    assert bytes(head[:6]) == b"GIF89a" and head[6] | head[7] << 8 == 600 and head[8] | head[9] << 8 == 195
    assert browser.js("window.__size") > 5000
    assert browser.js("document.getElementById('bShare').textContent") == "share"
    assert console_errors(browser) == 0


def test_konami_code_starts_and_ends_party_mode_and_the_pref_switches_it_off(browser, base):
    open_demo(browser, base, "#season=off")
    browser.wait("krOffice.modules().find(m => m.name === 'share').state === 'ok'")
    before = strip_sum(browser)
    press_code(browser)
    browser.wait("document.querySelector('[role=status][aria-live=polite].sr') && "
                 "Array.from(document.querySelectorAll('.sr')).some(e => e.textContent === 'Party mode on.')")
    wait_frame(browser, 60)
    keep_shot(browser, "share-party.png")
    during = strip_sum(browser)
    assert during != before
    press_code(browser)
    browser.wait("Array.from(document.querySelectorAll('.sr')).some(e => e.textContent === 'Party mode is over.')")
    # with the easter eggs off, the code does nothing
    browser.js("(() => { krOffice.api('share').prefs.set('share-eggs', false); return 1; })()")
    press_code(browser)
    wait_frame(browser, 60)
    assert browser.js("Array.from(document.querySelectorAll('.sr')).some(e => e.textContent === 'Party mode on.')") is False
    assert console_errors(browser) == 0


def test_december_lights_show_and_the_pref_hides_them(browser, base):
    open_demo(browser, base, "#season=december")
    browser.wait("krOffice.modules().find(m => m.name === 'share').state === 'ok'")
    pin_day(browser)  # the night lighting would change the colours of the top edge
    top = "(() => { const c = document.getElementById('cv'), k = c.width / 1400; const d = c.getContext('2d').getImageData(0, 0, c.width, Math.round(8 * k)).data;" \
          " const seen = new Set(); for (let i = 0; i < d.length; i += 4) seen.add(d[i] + ',' + d[i + 1] + ',' + d[i + 2]); return seen.size; })()"
    lit = browser.js(top)
    keep_shot(browser, "share-lights.png")
    browser.js("(() => { krOffice.api('share').prefs.set('share-eggs', false); return 1; })()")
    wait_frame(browser, 60)
    dark = browser.js(top)
    assert lit > dark + 3  # the bulbs add colours to the top edge
    assert console_errors(browser) == 0


def test_master_pref_off_disables_the_buttons(browser, base):
    open_demo(browser, base)
    browser.wait("krOffice.modules().find(m => m.name === 'share').state === 'ok'")
    browser.js("(() => { krOffice.api('share').prefs.set('share', false); return 1; })()")
    assert browser.wait("document.getElementById('bShare').textContent === 'share: off'")
    browser.js("(() => { document.getElementById('bShare').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    off = browser.js("Array.from(document.querySelectorAll('.kro-dialog button')).filter(b => b.disabled).map(b => b.textContent)")
    assert off == ["save PNG", "record GIF (5 s)"]
    keep_shot(browser, "share-off.png")
    browser.run("press", "Escape")
    browser.js("(() => { krOffice.api('share').prefs.remove('share'); krOffice.api('share').prefs.remove('share-eggs'); return 1; })()")
    assert console_errors(browser) == 0

