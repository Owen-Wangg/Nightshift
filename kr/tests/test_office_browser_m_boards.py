"""kr office module "boards" in a real browser: the task whiteboard and the pull request corkboard on the wall.

Run it like test_office_browser.py (KR_BROWSER_TESTS=1, playwright-cli and Chromium); KR_BROWSER_SHOTS=<folder> keeps pictures.
"""

from __future__ import annotations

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
    # the whiteboard is paper coloured (#f4f6f8) at its middle; the old background there is the purple wall
    px = browser.js("(() => { const c = document.getElementById('cv'), g = c.getContext('2d'), s = c.width / 1200;"
                    " return Array.from(g.getImageData(Math.round(12 * s), Math.round(60 * s), 1, 1).data).slice(0, 3); })()")
    assert px != [0x5B, 0x4A, 0x68]

