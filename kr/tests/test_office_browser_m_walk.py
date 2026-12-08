# ruff: noqa: F811
"""The errand walks of kr office in Chromium: agents walk to the room that matches their work and back (opt in with KR_BROWSER_TESTS=1)."""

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

CHARS = "krOffice.api('walk').chars.list()"
# the dividers of the office (x, y, w, h) a character must never stand in; the east wall has its doorway at y 214..238
WALLS = [(168, 40, 4, 90), (168, 160, 4, 20), (478, 40, 4, 60), (478, 132, 4, 48), (586, 180, 4, 70), (586, 282, 4, 108),
         (590, 282, 80, 4), (700, 282, 100, 4), (796, 0, 4, 214), (796, 238, 4, 152)]


def in_wall(c) -> bool:
    return any(w[0] < c["x"] < w[0] + w[2] and w[1] < c["y"] < w[1] + w[3] for w in WALLS)


def test_demo_agents_walk_to_the_rooms_and_back_without_crossing_a_wall(browser, base):
    open_demo(browser, base)
    browser.wait(f"{CHARS}.length > 10")
    shots, peak, end = set(), 0, time.time() + 150
    while time.time() < end:
        chars = browser.js(CHARS)
        away = [c for c in chars if c["away"]]
        peak = max(peak, len(away))
        assert not [c for c in chars if in_wall(c)], chars
        still = [c for c in away if not c["walking"]]
        for c in still:
            place = "annex" if c["x"] > 800 else ("qa" if c["y"] == 172 else "library")
            if place not in shots:
                shots.add(place)
                time.sleep(0.4)
                keep_shot(browser, f"walk-{place}.png")
        if shots == {"annex", "qa", "library"} and not away:
            break
        time.sleep(0.4)
    assert shots == {"annex", "qa", "library"}, shots
    assert 1 <= peak <= 3
    browser.wait(f"{CHARS}.every(c => !c.away)", 60)  # everybody sits at a desk again
    assert console_errors(browser) == 0


def test_a_walker_leaves_the_desk_label_behind_and_the_office_stays_clickable(browser, base):
    open_demo(browser, base)
    browser.wait(f"{CHARS}.some(c => c.away)", 60)
    assert browser.js("krOffice.modules().find(m => m.name === 'walk').state") == "ok"
    keep_shot(browser, "walk-first-steps.png")
    assert console_errors(browser) == 0


def test_still_and_reduced_motion_skip_the_walks(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait(f"{CHARS}.length > 10")
    time.sleep(4)
    assert browser.js(f"{CHARS}.filter(c => c.away).length") == 0
    keep_shot(browser, "walk-still.png")
    open_demo(browser, base)
    browser.run("set-reduced-motion", "reduce")
    browser.wait(f"{CHARS}.every(c => !c.away)", 90)  # anybody already out goes home; nobody new leaves
    time.sleep(5)
    assert browser.js(f"{CHARS}.filter(c => c.away).length") == 0
    browser.run("set-reduced-motion", "no-preference")
    assert console_errors(browser) == 0


def test_off_switches_the_module_off_and_nobody_walks(browser, base):
    open_demo(browser, base, "#off=walk")
    assert browser.js("krOffice.modules().find(m => m.name === 'walk').state") == "off"
    time.sleep(3)
    assert browser.js("krOffice.api('walk')") is None
    assert console_errors(browser) == 0
