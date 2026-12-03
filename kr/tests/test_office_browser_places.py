# ruff: noqa: F811
"""Where a job stands says its state: the move between places and the freeze while a panel is open (Chromium, KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import json

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

API = "krOffice.api(krOffice.modules().find(m => m.state === 'ok').name)"
CHARS = (f"(() => {{ const out = {{}}; {API}.characters().forEach(c => {{ out[c.id] = {{ x: Math.round(c.x * 10) / 10, y: Math.round(c.y * 10) / 10,"
         " place: c.place, walking: c.walking, waiting: c.waiting, home: c.home }; }); return out; })()")
HELP_X = (610, 676, 742)


def chars(browser) -> dict:
    return browser.js(CHARS)


def step_twice_and_read(browser):
    """The demo script: a job finishes (e3c3), then 7fcd fails; the page reads the list at once."""
    browser.js(f"(() => {{ krDemo.step(); krDemo.step(); {API}.refresh(); return 1; }})()")


def only_it_moved(before: dict, after: dict, moved: set[str]) -> list[str]:
    return [i for i in before if i in after and i not in moved and (before[i]["x"], before[i]["y"], before[i]["place"]) != (after[i]["x"], after[i]["y"], after[i]["place"])]


def test_a_job_that_fails_walks_to_the_help_desk_and_nobody_else_moves(browser, base):
    open_demo(browser, base)
    browser.wait(f"{API}.characters().length >= 20")
    before = chars(browser)
    fid = next(i for i in before if i.endswith("7fcd"))
    assert before[fid]["place"] == "desk"
    step_twice_and_read(browser)
    walking = browser.wait(f"(() => {{ const c = {API}.characters().find(c => c.id === {json.dumps(fid)}); return c && c.place === 'help' ? c : null; }})()")
    assert walking["place"] == "help"
    browser.wait(f"{API}.characters().find(c => c.id === {json.dumps(fid)}).walking === false")  # the walk is short: it arrives
    after = chars(browser)
    assert after[fid]["place"] == "help" and after[fid]["x"] in HELP_X and not after[fid]["waiting"]
    assert only_it_moved(before, after, {fid}) == []  # every other character stands exactly where it stood
    homes = [(c["x"], c["y"]) for c in after.values() if c["place"] in ("help", "guard", "stale", "desk") and not c["walking"] and c["home"]]
    assert len(homes) == len(set(homes)), "two characters at one spot"
    keep_shot(browser, "places-moved.png")
    assert console_errors(browser) == 0


def test_the_walk_is_instant_under_reduced_motion(browser, base):
    browser.run("set-reduced-motion", "reduce")
    open_demo(browser, base)
    browser.wait(f"{API}.characters().length >= 20")
    fid = next(i for i in chars(browser) if i.endswith("7fcd"))
    step_twice_and_read(browser)
    now = browser.wait(f"(() => {{ const c = {API}.characters().find(c => c.id === {json.dumps(fid)}); return c && c.place === 'help' ? c : null; }})()")
    assert now["walking"] is False  # there was no walk: the first frame with the new place has it standing there
    assert now["x"] in HELP_X


def test_nobody_moves_while_the_panel_is_open_and_the_job_walks_when_it_closes(browser, base):
    open_demo(browser, base)
    browser.wait(f"{API}.characters().length >= 20")
    before = chars(browser)
    fid = next(i for i in before if i.endswith("7fcd"))
    other = next(i for i in before if i.endswith("11ee"))
    browser.js("(() => { window.__open('11ee'); return 1; })()")
    browser.wait("document.getElementById('panel').classList.contains('open')")
    step_twice_and_read(browser)
    browser.wait(f"{API}.job({json.dumps(fid)}).state === 'finished'")  # the page has the new state ...
    browser.js("new Promise(r => setTimeout(() => r(1), 1500))")   # ... and gives it time to walk, which it must not
    held = chars(browser)
    assert held[fid]["place"] == "desk" and held[fid]["waiting"] is True
    assert only_it_moved(before, held, set()) == [], "someone moved with the panel open"
    keep_shot(browser, "places-frozen.png")
    browser.run("press", "Escape")
    browser.wait("!document.getElementById('panel').classList.contains('open')")
    browser.wait(f"{API}.characters().find(c => c.id === {json.dumps(fid)}).place === 'help'")
    browser.wait(f"{API}.characters().find(c => c.id === {json.dumps(fid)}).walking === false")
    after = chars(browser)
    assert after[fid]["x"] in HELP_X and after[other]["place"] == before[other]["place"]
    assert only_it_moved(before, after, {fid}) == []


def test_with_the_panel_open_the_plates_stay_readable_at_1280_by_720(browser, base):
    browser.run("resize", "1280", "720")
    open_demo(browser, base, "&n=30")
    browser.wait(f"{API}.characters().length >= 20")
    closed = browser.js("document.getElementById('cv').getBoundingClientRect().width / 800")
    browser.js("(() => { const j = " + API + ".jobs().find(j => j.state === 'finished' && j.exit_code); " + API + ".openJob(j.id); return 1; })()")
    browser.wait("document.getElementById('panel').classList.contains('open')")
    browser.wait("document.getElementById('cv').getBoundingClientRect().width / 800 < " + str(closed))
    scale = browser.js("document.getElementById('cv').getBoundingClientRect().width / 800")
    assert scale >= 1.0, scale  # never below one CSS pixel per logical pixel
    assert 8 * scale >= 7, scale  # a plate id is 8 px bold: at least 7 px on the screen
    assert 6 * scale >= 6, scale  # the smallest text (the reason line, the sign counts) is 6 px
    keep_shot(browser, "places-panel.png")


def test_bubbles_never_cover_a_plate_an_icon_or_a_sign_and_none_for_blocked_or_failed(browser, base):
    open_demo(browser, base, "&n=30#still=1")
    browser.wait("window.__krBubble && window.__krBubble.shown().length > 0")
    for _ in range(3):  # rotate through the windows of three bubbles
        bubbles = browser.js("window.__krBubble.shown()")
        labels = browser.js("krOffice.api('bubble').labels()")
        assert bubbles
        for b in bubbles:
            for lab in labels:
                hit = b["x"] < lab["x"] + lab["w"] and b["x"] + b["w"] > lab["x"] and b["y"] < lab["y"] + lab["h"] and b["y"] + b["h"] > lab["y"]
                assert not hit, (b, lab)
        states = {j["id"]: (j["state"], j["activity"]) for j in browser.js("krOffice.api('bubble').jobs()")}
        desks = {d["job"]: d for d in browser.js("krOffice.api('bubble').desks()")}
        for b in bubbles:
            assert states[b["job"]][0] == "running" and states[b["job"]][1] not in ("blocked", "failed") and b["job"] in desks
        browser.js("new Promise(r => setTimeout(() => r(1), 7100))")
    assert console_errors(browser) == 0


def open_empty(browser, base, tail: str = ""):
    """The demo with no job: the header counts are all zero, so the page is ready when the note shows."""
    url = f"{base}/?token=tok&demo=1&n=0{tail}"
    if browser.opened:
        browser.run("goto", url)
    else:
        assert "opened with pid" in browser.run("open", "--browser=chromium", url, timeout=240)
        browser.opened = True
    browser.wait("krOffice.modules().length >= 8 && krOffice.modules().every(m => m.state !== 'new') && document.getElementById('emptyMsg').hidden === false")


def test_no_job_at_all_has_no_vacant_signs_and_the_note_covers_no_room_label(browser, base):
    browser.run("resize", "1280", "720")
    open_empty(browser, base)
    browser.js("new Promise(r => setTimeout(() => r(1), 800))")
    note = browser.js("(() => { const r = document.getElementById('emptyMsg').getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })()")
    cv = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()")
    signs = [lab for lab in browser.js("krOffice.api('bubble').labels()") if lab["kind"] == "sign"]
    assert len(signs) >= 8
    for s in signs:
        sx0, sy0 = cv[0] + s["x"] / 800 * cv[2], cv[1] + s["y"] / 390 * cv[3]
        sx1, sy1 = cv[0] + (s["x"] + s["w"]) / 800 * cv[2], cv[1] + (s["y"] + s["h"]) / 390 * cv[3]
        assert not (sx0 < note[2] and sx1 > note[0] and sy0 < note[3] and sy1 > note[1]), (s, note)
    assert browser.js("krOffice.api('bubble').desks().length") == 0  # no desk without a job
    keep_shot(browser, "places-n0.png")
    assert console_errors(browser) == 0


def test_the_ops_racks_light_one_rack_per_session_and_stay_dark_otherwise(browser, base):
    def lit(tail):
        open_demo(browser, base, tail)
        browser.wait(f"{API}.characters().length >= 1")
        browser.js("new Promise(r => setTimeout(() => r(1), 700))")
        return browser.js(
            "(() => { const cv = document.getElementById('cv'), k = cv.width / 800, c = cv.getContext('2d'); const out = [];"
            " for (let i = 0; i < 7; i++) { const d = c.getImageData(Math.round((604 + i * 27 + 4) * k), Math.round(306 * k), 1, 1).data; out.push(d[1] > 120); }"
            " return out; })()")

    # the first lamp of a rack: grey (green channel about 60) on a dark rack, green or amber on a lit one
    dark = lit("")
    two = lit("&sessions=2")
    assert not any(dark), dark
    assert two[:2] == [True, True] and not any(two[2:]), two
