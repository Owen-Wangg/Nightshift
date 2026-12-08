"""kr office module "terminal" in Chromium: the read-only panel, colours, follow, pause and search.

Opt in with KR_BROWSER_TESTS=1 (see test_office_browser.py); KR_BROWSER_SHOTS=<folder> keeps pictures to look at.
"""

# ruff: noqa: F811
from __future__ import annotations

import threading

from test_office import BUCKET, DEV, J1, StubS3, running_job
from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    open_page,
    pytestmark,
    s3,
)

from kiro_remote import office

OPEN = "document.getElementById('bTerminal').click()"
LINES = "document.querySelectorAll('.kro-term .out .ln').length"


def open_terminal(browser, base, tail: str = ""):
    open_demo(browser, base, tail)
    browser.wait("krOffice.modules().find(m => m.name === 'terminal').state === 'ok'")
    browser.js(f"(() => {{ {OPEN}; return 1; }})()")
    browser.wait(f"{LINES} > 3")


def test_button_opens_a_dialog_with_colours_and_no_input_but_the_search(browser, base):
    open_terminal(browser, base, "#still=1")
    assert browser.js("document.activeElement.closest('.kro-dialog') !== null")
    assert browser.js("Array.from(document.querySelectorAll('.kro-term input, .kro-term textarea')).map(i => i.type)") == ["search"]
    assert browser.js("document.querySelectorAll('.kro-term .out .f6').length") > 0  # [tool] lines are cyan
    assert "\x1b" not in browser.js("document.querySelector('.kro-term .out').textContent")
    assert "[36m" not in browser.js("document.querySelector('.kro-term .out').textContent")
    assert browser.js("document.querySelector('.kro-term .st').textContent").startswith("following")
    keep_shot(browser, "terminal-open.png")
    browser.run("press", "Escape")
    assert browser.js("document.querySelector('.kro-dialog')") is None
    assert console_errors(browser) == 0


def test_pause_freezes_the_view_and_resume_catches_up(browser, base):
    open_terminal(browser, base)
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-term button')).find(b => b.textContent === 'pause').click(); return 1; })()")
    frozen = browser.js(LINES)
    browser.wait("/paused, \\d+ new/.test(document.querySelector('.kro-term .st').textContent)", 15)
    assert browser.js(LINES) == frozen
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-term button')).find(b => b.textContent === 'resume').click(); return 1; })()")
    browser.wait(f"{LINES} > {frozen}")


def test_search_marks_matches_and_steps_through_them(browser, base):
    open_terminal(browser, base)
    browser.js("(() => { const i = document.querySelector('.kro-term input'); i.value = 'tool'; i.dispatchEvent(new Event('input')); return 1; })()")
    marks = browser.js("document.querySelectorAll('.kro-term .hit').length")
    assert marks > 1
    assert browser.js("document.querySelectorAll('.kro-term .hit.cur').length") == 1
    assert "match 1 of" in browser.js("document.querySelector('.kro-term .st').textContent")
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-term button')).find(b => b.title === 'Next match').click(); return 1; })()")
    assert "match 2 of" in browser.js("document.querySelector('.kro-term .st').textContent")
    keep_shot(browser, "terminal-search.png")
    browser.js("(() => { const i = document.querySelector('.kro-term input'); i.value = 'zzzz-nothing'; i.dispatchEvent(new Event('input')); return 1; })()")
    assert "no match" in browser.js("document.querySelector('.kro-term .st').textContent")


def test_another_job_can_be_followed_and_the_view_scrolls_to_the_end(browser, base):
    open_terminal(browser, base)
    options = browser.js("Array.from(document.querySelectorAll('.kro-term select option')).length")
    assert options >= 5
    browser.js("(() => { const s = document.querySelector('.kro-term select'); s.selectedIndex = s.options.length - 1; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait(f"{LINES} > 1")
    assert browser.js("(() => { const o = document.querySelector('.kro-term .out'); return o.scrollTop + o.clientHeight >= o.scrollHeight - 8; })()")


def test_off_removes_the_button(browser, base):
    open_demo(browser, base, "#off=terminal")
    assert browser.js("document.getElementById('bTerminal')") is None
    assert console_errors(browser) == 0


def test_a_real_server_log_with_escaped_colours(browser):
    store = StubS3()
    running_job(store, J1, log="plain\n\x1b[31mred line\x1b[0m\nlast\n")
    srv = office.make_server(store, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        open_page(browser, f"http://127.0.0.1:{srv.server_address[1]}/?token=tok")
        browser.wait("krOffice.modules().find(m => m.name === 'terminal').state === 'ok'")
        browser.wait("krOffice.api('terminal').jobs().length > 0")
        browser.js(f"(() => {{ {OPEN}; return 1; }})()")
        browser.wait("document.querySelector('.kro-term .out .f1') !== null")
        assert browser.js("document.querySelector('.kro-term .out .f1').textContent") == "red line"
        assert "u001b" not in browser.js("document.querySelector('.kro-term .out').textContent")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)
