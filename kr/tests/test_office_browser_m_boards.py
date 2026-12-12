"""kr office module "boards" in a real browser: the pull request corkboard on the wall (the task whiteboard is gone).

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
    pytestmark,
    s3,
)

PRS = "document.querySelector('#regions button[aria-label^=\"Pull request board\"]')"


def press_escape(browser) -> None:  # noqa: F811
    browser.js("(() => { const t = document.querySelector('.kro-dialog') || document.body;"
               " t.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return 1; })()")


def test_the_pr_board_hangs_on_the_wall_and_nothing_else_is_a_board(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    assert browser.js("['wb', 'pr', 'boards'].every(i => document.getElementById(i) === null)") is True
    assert browser.js("document.body.classList.contains('kr-boards-wall')") is False  # the class is gone with the fallback
    assert browser.js("document.querySelector('#regions button[aria-label^=\"Task board\"]')") is None
    label = browser.js(f"{PRS}.getAttribute('aria-label')")
    assert "8 branches" in label and "Enter" in label and "newest agent/" in label
    assert browser.js("krOffice.modules().find(m => m.name === 'boards').state") == "ok"
    assert console_errors(browser) == 0
    keep_shot(browser, "boards-wall.png")


def test_a_click_zooms_into_the_board_and_the_job_id_opens_the_job_then_zooms_out(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js(f"(() => {{ {PRS}.click(); return 1; }})()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    assert browser.wait("document.querySelectorAll('.kb-card').length === 8")
    assert browser.wait("document.getElementById('stage').classList.contains('zoomed')")
    assert browser.js("document.querySelector('.kro-dialog').getAttribute('aria-modal')") == "true"
    keep_shot(browser, "boards-prs-expanded.png")
    browser.js("(() => { document.querySelector('.kb-card .meta button').click(); return 1; })()")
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


def test_the_expanded_board_keeps_the_filters_and_shows_honest_pr_cards(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait("window.__shown().length === 2")
    browser.js(f"(() => {{ {PRS}.click(); return 1; }})()")
    browser.wait("!!document.querySelector('.kro-dialog')")
    assert "role = qa" in browser.js("document.querySelector('.kb-bar').textContent")
    browser.js("(() => { document.querySelector('.kb-bar button').click(); return 1; })()")  # clear filters
    assert browser.wait("document.querySelectorAll('.kb-card').length === 8")
    cards = browser.js("Array.from(document.querySelectorAll('.kb-card')).map(c => c.textContent)")
    assert any("agent/readme-quickstart" in c and "2 files, +41 -6, 3 commits" in c and "tests: 380 passed" in c for c in cards)
    assert not any("merged" in c.lower() for c in cards)  # the data never says merged
    links = browser.js("Array.from(document.querySelectorAll('.kb-card a.open')).map(a => [a.href, a.rel, a.target])")
    assert links and all(h.startswith("https://github.com/") and "noopener" in r and t == "_blank" for h, r, t in links)


def test_the_keyboard_can_reach_and_open_the_board(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js(f"(() => {{ {PRS}.focus(); return 1; }})()")
    assert browser.js("document.activeElement.getAttribute('aria-label').startsWith('Pull request board')") is True
    browser.run("press", "Enter")
    assert browser.wait("!!document.querySelector('.kro-dialog') && document.querySelectorAll('.kb-card').length > 0")
    assert browser.wait("document.activeElement && document.activeElement.closest('.kro-dialog') !== null")
    assert browser.wait("document.getElementById('stage').classList.contains('zoomed')")
    keep_shot(browser, "boards-prs-zoom.png")
    press_escape(browser)
    assert browser.wait("!document.querySelector('.kro-dialog')")


def test_the_wall_is_drawn_in_the_canvas_pixels(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    # a branch card is paper coloured (#f4f6f8) right of its text; the QA lab wall there is a light floor tone
    px = browser.js("(() => { const c = document.getElementById('cv'), g = c.getContext('2d'), s = c.width / 800;"
                    " return Array.from(g.getImageData(Math.round(700 * s), Math.round(62 * s), 1, 1).data).slice(0, 3); })()")
    assert px == [0xF4, 0xF6, 0xF8]


def test_the_board_is_a_small_prop_on_the_qa_lab_wall_and_covers_nothing(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    boxes = {r["id"]: r for r in browser.js("krOffice.api('boards').regions.list()")}
    assert set(boxes) == {"pr-board"}
    qa = browser.js("(() => { const a = krOffice.api('boards'); return { w: a.world.h, desks: a.desks().filter(d => d.pool === 'qa').map(d => [d.x, d.y]) }; })()")
    assert qa["w"] == 390  # the office world is 390 logical pixels high
    r = boxes["pr-board"]
    assert 480 <= r["x"] and r["x"] + r["w"] <= 796 and r["y"] >= 40 and r["y"] + r["h"] <= 100, r  # on the wall of the QA lab
    for dx, dy in qa["desks"]:
        assert r["y"] + r["h"] < dy - 28 or r["x"] + r["w"] < dx - 27 or dx + 27 < r["x"], (r, dx, dy)  # clear of the QA desks and their characters
    # no other clickable area is under the board
    others = browser.js("(() => { const out = []; krOffice.modules().forEach(m => { if (m.name === 'boards' || m.state !== 'ok') return;"
                        " try { krOffice.api(m.name).regions.list().forEach(r => out.push(r)); } catch (e) {} }); return out; })()")
    for o in others:
        assert o["x"] + o["w"] <= r["x"] or r["x"] + r["w"] <= o["x"] or o["y"] + o["h"] <= r["y"] or r["y"] + r["h"] <= o["y"], (o, r)


def test_hover_and_focus_highlight_the_board_and_show_the_tooltip(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.wait(f"!!{PRS}")
    browser.js(f"(() => {{ {PRS}.focus(); return 1; }})()")
    assert browser.wait("krOffice.api('boards').regions.list().length === 1")
    # the dashed outline is drawn around the focused board: accent coloured pixels on its top edge
    time.sleep(0.4)
    hit = browser.js("(() => { const c = document.getElementById('cv'), g = c.getContext('2d'), s = c.width / 800;"
                     " const d = g.getImageData(Math.round(540 * s), Math.round(44 * s), Math.round(170 * s), Math.max(1, Math.round(s)) * 2).data;"
                     " let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] > 240 && d[i + 1] > 190 && d[i + 1] < 230 && d[i + 2] > 110 && d[i + 2] < 160) n++; return n; })()")
    assert hit > 5
    browser.js("(() => { document.activeElement.blur(); return 1; })()")
    # the mouse over the board sets the native tooltip of the canvas to the board's label
    browser.js("(() => { const c = document.getElementById('cv'), r = c.getBoundingClientRect(), s = r.width / 800;"
               " c.dispatchEvent(new MouseEvent('mousemove', { clientX: r.left + 620 * s, clientY: r.top + 66 * s, bubbles: true })); return 1; })()")
    assert browser.js("document.getElementById('cv').title").startswith("Pull request board")


def test_boards_off_removes_the_board_and_nothing_takes_its_place(browser, base):  # noqa: F811
    open_demo(browser, base, "#off=boards")
    browser.wait("krOffice.modules().find(m => m.name === 'boards').state === 'off'")
    assert browser.js(f"{PRS}") is None
    assert browser.js("['wb', 'pr', 'boards'].every(i => document.getElementById(i) === null)") is True
    assert console_errors(browser) == 0
