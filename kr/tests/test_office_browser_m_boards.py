"""kr office module "boards" in a real browser: the task whiteboard and the pull request corkboard on the wall.

Run it like test_office_browser.py (KR_BROWSER_TESTS=1, playwright-cli and Chromium); KR_BROWSER_SHOTS=<folder> keeps pictures.
"""

from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401  (fixtures and the opt-in mark)
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pin_day,
    pytestmark,
    s3,
)

TASK = "document.querySelector('#regions button[aria-label^=\"Task board\"]')"
PRS = "document.querySelector('#regions button[aria-label^=\"Pull request board\"]')"


def press_escape(browser) -> None:  # noqa: F811
    browser.js("(() => { const t = document.querySelector('.kro-dialog') || document.body;"
               " t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return 1; })()")


def test_the_boards_hang_on_the_wall_and_the_floating_panels_are_hidden(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK} && !!{PRS}")
    assert browser.js("document.body.classList.contains('kr-boards-wall')") is True
    assert browser.js("getComputedStyle(document.getElementById('wb')).visibility") == "hidden"
    assert browser.js("getComputedStyle(document.getElementById('pr')).visibility") == "hidden"
    label = browser.js(f"{TASK}.getAttribute('aria-label')")
    assert "21 jobs" in label and "Enter" in label
    assert "8 branches" in browser.js(f"{PRS}.getAttribute('aria-label')")
    assert browser.js("krOffice.modules().find(m => m.name === 'boards').state") == "ok"
    assert console_errors(browser) == 0
    keep_shot(browser, "boards-wall.png")


def test_a_click_zooms_into_the_task_board_and_a_note_opens_the_job_then_zooms_out(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK}")
    browser.js(f"(() => {{ {TASK}.click(); return 1; }})()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    assert browser.wait("document.querySelectorAll('.kb-note').length === 21")  # every job, not only the first ones
    assert browser.wait("(() => { const s = document.getElementById('stage'); return s.classList.contains('zoomed'); })()")
    assert browser.js("document.querySelector('.kro-dialog').getAttribute('aria-modal')") == "true"
    assert browser.js("document.querySelectorAll('.kb-col').length") == 4
    keep_shot(browser, "boards-tasks-expanded.png")
    browser.js("(() => { document.querySelector('.kb-note').click(); return 1; })()")
    assert browser.wait("document.getElementById('panel').classList.contains('open')")
    assert browser.js("document.querySelector('.kro-dialog')") is None
    assert browser.wait("!document.getElementById('stage').classList.contains('zoomed')")
    assert console_errors(browser) == 0


def test_escape_closes_the_expanded_board_and_zooms_back_out(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js(f"(() => {{ {PRS}.click(); return 1; }})()")
    assert browser.wait("document.querySelectorAll('.kb-card').length > 0")
    press_escape(browser)
    assert browser.wait("!document.querySelector('.kro-dialog') && !document.getElementById('stage').classList.contains('zoomed')")


def test_expanded_boards_keep_the_filters_and_show_honest_pr_cards(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK}")
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait("document.querySelectorAll('.note').length === 2")
    browser.js(f"(() => {{ {TASK}.click(); return 1; }})()")
    assert browser.wait("document.querySelectorAll('.kb-note').length === 2")
    assert "role = qa" in browser.js("document.querySelector('.kb-bar').textContent")
    browser.js("(() => { document.querySelector('.kb-bar button').click(); return 1; })()")  # clear filters
    assert browser.wait("document.querySelectorAll('.kb-note').length === 21")
    press_escape(browser)
    browser.wait("!document.querySelector('.kro-dialog')")
    browser.js(f"(() => {{ {PRS}.click(); return 1; }})()")
    browser.wait("document.querySelectorAll('.kb-card').length > 0")
    cards = browser.js("Array.from(document.querySelectorAll('.kb-card')).map(c => c.textContent)")
    assert any("agent/readme-quickstart" in c and "2 files, +41 -6, 3 commits" in c and "tests: 380 passed" in c for c in cards)
    assert not any("merged" in c.lower() for c in cards)  # the data never says merged
    links = browser.js("Array.from(document.querySelectorAll('.kb-card a.open')).map(a => [a.href, a.rel, a.target])")
    assert links and all(h.startswith("https://github.com/") and "noopener" in r and t == "_blank" for h, r, t in links)
    keep_shot(browser, "boards-prs-expanded.png")


def test_the_pref_off_brings_the_floating_boards_back_and_on_hangs_them_again(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK}")
    browser.js("(() => { krOffice.api('boards').prefs.set('boards', false); return 1; })()")
    assert browser.wait("getComputedStyle(document.getElementById('wb')).visibility === 'visible'")
    assert browser.js(f"{TASK}") is None
    assert browser.js("!!document.querySelector('.kb-wallbtn')") is True
    browser.js("(() => { document.querySelector('.kb-wallbtn').click(); return 1; })()")
    assert browser.wait(f"!!{TASK} && getComputedStyle(document.getElementById('wb')).visibility === 'hidden'")
    assert browser.js("document.querySelector('.kb-wallbtn')") is None
    assert console_errors(browser) == 0


def test_the_keyboard_can_reach_and_open_the_boards(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK}")
    browser.js(f"(() => {{ {TASK}.focus(); return 1; }})()")
    assert browser.js("document.activeElement.getAttribute('aria-label').startsWith('Task board')") is True
    browser.js(f"(() => {{ {TASK}.click(); return 1; }})()")
    assert browser.wait("document.activeElement && document.activeElement.closest('.kro-dialog') !== null")
    press_escape(browser)
    assert browser.wait("!document.querySelector('.kro-dialog')")


def test_the_wall_is_drawn_in_the_canvas_pixels(browser, base):  # noqa: F811
    open_demo(browser, base)
    pin_day(browser)  # the night lighting would change the wall colour too
    browser.wait(f"!!{TASK}")
    # the whiteboard is paper coloured (#f4f6f8) between its counts and its footer; the QA lab wall there is a light floor tone
    px = browser.js("(() => { const c = document.getElementById('cv'), g = c.getContext('2d'), s = c.width / 1200;"
                    " return Array.from(g.getImageData(Math.round(635 * s), Math.round(80 * s), 1, 1).data).slice(0, 3); })()")
    assert px == [0xF4, 0xF6, 0xF8]


def test_the_boards_are_small_props_on_the_qa_lab_wall_and_do_not_cover_anything(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK} && !!{PRS}")
    regions = browser.js("krOffice.api('boards').regions.list()")
    boxes = {r["id"]: r for r in regions}
    assert set(boxes) == {"task-board", "pr-board"}
    qa = browser.js("(() => { const a = krOffice.api('boards'); return { w: a.world.h, desks: a.desks().filter(d => d.pool === 'qa').map(d => [d.x, d.y]) }; })()")
    assert qa["w"] == 390  # the office world is 390 logical pixels high
    for r in boxes.values():
        assert 80 <= r["w"] <= 100 and 40 <= r["h"] <= 56, r  # about 90 x 50
        assert 480 <= r["x"] and r["x"] + r["w"] <= 796 and r["y"] >= 40 and r["y"] + r["h"] <= 100, r  # on the wall of the QA lab
        for dx, dy in qa["desks"]:
            assert r["y"] + r["h"] < dy - 28 or r["x"] + r["w"] < dx - 27 or dx + 27 < r["x"], (r, dx, dy)  # clear of the QA desks and their characters
    a, b = boxes["task-board"], boxes["pr-board"]
    assert a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
    # no other clickable area is under a board
    others = browser.js("(() => { const out = []; krOffice.modules().forEach(m => { if (m.name === 'boards' || m.state !== 'ok') return;"
                        " try { krOffice.api(m.name).regions.list().forEach(r => out.push(r)); } catch (e) {} }); return out; })()")
    for o in others:
        for r in boxes.values():
            assert o["x"] + o["w"] <= r["x"] or r["x"] + r["w"] <= o["x"] or o["y"] + o["h"] <= r["y"] or r["y"] + r["h"] <= o["y"], (o, r)
    label = browser.js(f"{PRS}.getAttribute('aria-label')")
    assert "newest agent/" in label


def test_hover_and_focus_highlight_a_small_board_and_show_the_tooltip(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{TASK}")
    browser.js(f"(() => {{ {TASK}.focus(); return 1; }})()")
    assert browser.wait("krOffice.api('boards').regions.list().length === 2")
    # the dashed outline is drawn around the focused board: accent coloured pixels on its top edge
    time.sleep(0.4)
    hit = browser.js("(() => { const c = document.getElementById('cv'), g = c.getContext('2d'), s = c.width / 1200;"
                     " const d = g.getImageData(Math.round(632 * s), Math.round(44 * s), Math.round(90 * s), Math.max(1, Math.round(s)) * 2).data;"
                     " let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] > 240 && d[i + 1] > 190 && d[i + 1] < 230 && d[i + 2] > 110 && d[i + 2] < 160) n++; return n; })()")
    assert hit > 5
    browser.js("(() => { document.activeElement.blur(); return 1; })()")
    # the mouse over the board sets the native tooltip of the canvas to the board's label
    browser.js("(() => { const c = document.getElementById('cv'), r = c.getBoundingClientRect(), s = r.width / 1200;"
               " c.dispatchEvent(new MouseEvent('mousemove', { clientX: r.left + 677 * s, clientY: r.top + 66 * s, bubbles: true })); return 1; })()")
    assert browser.js("document.getElementById('cv').title").startswith("Task board")


def test_enter_on_a_small_board_zooms_and_opens_the_dialog(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js(f"(() => {{ {PRS}.focus(); return 1; }})()")
    browser.run("press", "Enter")
    assert browser.wait("!!document.querySelector('.kro-dialog') && document.querySelectorAll('.kb-card').length > 0")
    assert browser.wait("document.getElementById('stage').classList.contains('zoomed')")
    keep_shot(browser, "boards-prs-zoom.png")


def test_boards_off_puts_the_floating_boards_above_the_office_not_over_a_room(browser, base):  # noqa: F811
    open_demo(browser, base, "#off=boards")
    browser.wait("krOffice.modules().find(m => m.name === 'boards').state === 'off'")
    boxes = browser.js("(() => { const r = id => { const b = document.getElementById(id).getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };"
                       " return { wb: r('wb'), pr: r('pr'), cv: r('cv') }; })()")
    wb, pr, cv = boxes["wb"], boxes["pr"], boxes["cv"]
    assert wb[3] <= cv[1] + 1 and pr[3] <= cv[1] + 1 and wb[2] <= pr[0] + 1  # above the canvas, side by side
    assert browser.js("getComputedStyle(document.getElementById('wb')).visibility") == "visible"
    keep_shot(browser, "boards-fallback.png")
    assert console_errors(browser) == 0
