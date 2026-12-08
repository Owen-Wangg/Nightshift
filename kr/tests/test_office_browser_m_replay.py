"""kr office "replay" module in a real browser (see test_office_browser.py for how to run these: KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import json
import time

from test_office_browser import (  # noqa: F401  (the fixtures are used by name)
    base,
    browser,
    console_errors,
    keep_shot,
    open_page,
    pytestmark,
    s3,
)

STATUS = "document.getElementById('kr-replay-status').textContent"
# ids, states and start times of the page's jobs (the demo's log text keeps growing, so the whole copy is not compared)
JOBS = "window.krOffice.api('replay').jobs().map(j => [j.id, j.state, j.activity, j.started_at, j.elapsed_approx].join('|')).join(',')"


def press(browser, label: str) -> None:  # noqa: F811
    """Click the hidden button of a region (the keyboard route) by its aria-label."""
    ok = browser.js(f"(() => {{ const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label') === {json.dumps(label)});"
                    " if (!b) return false; b.click(); return true; })()")
    assert ok, f"no button labelled {label}"


def scrub(browser, fraction: float) -> None:  # noqa: F811
    """Press the mouse on the scrubber track at a fraction of its length (logical x 1012..1184 of the 1200 wide world)."""
    browser.js("(() => { const cv = document.getElementById('cv'), r = cv.getBoundingClientRect();"
               f" const x = r.left + (1012 + {fraction} * 172) / 1200 * r.width, y = r.top + 460 / 480 * r.height;"
               " cv.dispatchEvent(new PointerEvent('pointerdown', { clientX: x, clientY: y, button: 0, pointerId: 7, bubbles: true }));"
               " cv.dispatchEvent(new PointerEvent('pointerup', { clientX: x, clientY: y, button: 0, pointerId: 7, bubbles: true })); return 1; })()")


def shot(browser, name: str) -> None:  # noqa: F811
    """A picture of the gallery room, zoomed by the camera so a person can read it."""
    browser.js("(() => { window.krOffice.api('replay').camera.zoomTo({ x: 1004, y: 396, w: 188, h: 76 }, 0); return 1; })()")
    time.sleep(0.6)
    keep_shot(browser, name)
    browser.js("(() => { window.krOffice.api('replay').camera.reset(0); return 1; })()")


def test_replay_plays_steps_scrubs_and_returns_to_live_without_touching_the_data(browser, base):  # noqa: F811
    open_page(browser, f"{base}/?token=tok&demo=1")
    assert browser.js("window.krOffice.modules().filter(m => m.name === 'replay')[0].state") == "ok"
    before = browser.js(JOBS)
    browser.wait(f"{STATUS}.startsWith('Live')")
    shot(browser, "replay-live.png")

    press(browser, "Replay: play")
    browser.wait(f"{STATUS}.includes('playing')")
    assert browser.js(STATUS).startswith("Replay at ")
    browser.wait("(() => { const b = Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label') === 'Replay: pause'); return !!b; })()")
    press(browser, "Replay: pause")
    assert "paused" in browser.wait(f"{STATUS}.includes('paused') && {STATUS}")

    press(browser, "Replay speed 10x, press to change")  # the default is 10x: 3 -> 30x
    assert "speed 30x" in browser.js(STATUS)
    press(browser, "Replay: next event")
    first = browser.js(STATUS)
    press(browser, "Replay: next event")
    assert browser.js(STATUS) != first
    scrub(browser, 0.5)
    browser.wait(f"{STATUS}.includes('Replay at')")
    shot(browser, "replay-scrubbed.png")
    scrub(browser, 0.0)
    press(browser, "Replay: next event")
    shot(browser, "replay-first-events.png")
    press(browser, "Replay: play")
    time.sleep(1.5)
    shot(browser, "replay-playing.png")

    assert browser.js("document.querySelectorAll('.note').length") == 21  # the boards still show the live jobs
    press(browser, "Replay: back to live")
    assert browser.wait(f"{STATUS}.startsWith('Live')")
    assert browser.js(JOBS) == before
    assert console_errors(browser) == 0


def test_replay_has_labelled_keyboard_buttons_and_the_toggle_pref_removes_them(browser, base):  # noqa: F811
    open_page(browser, f"{base}/?token=tok&demo=1")
    labels = browser.js("Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => l.startsWith('Replay'))")
    for want in ("Replay: previous event", "Replay: play", "Replay: next event", "Replay: showing live", "Replay: hide"):
        assert want in labels
    assert any(label.startswith("Replay speed") for label in labels) and any(label.startswith("Replay timeline") for label in labels)
    # Enter on a focused button works (the buttons are real buttons): focus the play button and press Enter
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(x => x.getAttribute('aria-label') === 'Replay: play').focus(); return 1; })()")
    browser.run("press", "Enter")
    assert browser.wait(f"{STATUS}.includes('playing')")
    press(browser, "Replay: hide")
    browser.wait("!Array.from(document.querySelectorAll('#regions button')).some(b => b.getAttribute('aria-label') === 'Replay: play')")
    assert browser.js("localStorage.getItem('kr-office-pref-replay')") == "false"
    shot(browser, "replay-off.png")
    press(browser, "Replay: show")
    browser.wait("Array.from(document.querySelectorAll('#regions button')).some(b => b.getAttribute('aria-label') === 'Replay: play')")
    assert browser.js("localStorage.getItem('kr-office-pref-replay')") == "true"
    assert browser.js(STATUS).startswith("Live")  # switching it on again returns to live
    assert console_errors(browser) == 0
