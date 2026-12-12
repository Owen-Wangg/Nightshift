# ruff: noqa: F811
"""The kr office header, the More menu, the attention strip and the legend in Chromium. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import threading

from test_office import BUCKET, DEV, J1, StubS3, running_job
from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_page,
    pytestmark,
    s3,
)

from kiro_remote import office

COUNTS = """(() => { const o = {}; document.querySelectorAll('#counts button.cnt').forEach(b => { o[b.dataset.state] = Number(b.textContent.split(' ').pop()); }); return o; })()"""
BOARD = """(() => Array.from(document.querySelectorAll('#cols .col h3 span:last-child')).map(n => Number(n.textContent)))()"""


def test_header_state_counts_match_the_tab_title_and_the_board(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    counts = browser.js(COUNTS)
    assert counts["running"] > 0 and counts["failed"] > 0 and counts["blocked"] > 0 and counts["done"] > 0
    title = browser.js("document.title")
    for key in ("running", "blocked", "failed"):
        assert f"{counts[key]} {key}" in title
    # the task board columns: active (running + stale), blocked, done, failed
    assert browser.js(BOARD) == [counts["running"] + counts.get("stale", 0), counts["blocked"], counts["done"], counts["failed"]]
    assert "loaded" in browser.js("document.getElementById('wbTotal').textContent")
    assert browser.js("document.getElementById('dev').textContent").startswith("developer: ")
    assert browser.js("document.getElementById('stats')") is None  # the median and longest line is gone
    assert console_errors(browser) == 0


def test_a_header_count_sets_and_clears_the_state_filter(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { document.querySelector('#counts button[data-state=failed]').click(); return 1; })()")
    assert browser.wait("document.getElementById('fState').value === 'failed' && document.querySelectorAll('.note').length === 4")
    assert browser.js("document.querySelector('#counts button[data-state=failed]').getAttribute('aria-pressed')") == "true"
    assert "state=failed" in browser.js("location.hash")
    browser.js("(() => { document.querySelector('#counts button[data-state=failed]').click(); return 1; })()")
    assert browser.wait("document.getElementById('fState').value === '' && document.querySelectorAll('.note').length === 21")


def test_more_menu_holds_the_extra_buttons_and_works_from_the_keyboard(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    assert browser.js("document.getElementById('menu').hidden") is True
    # the filter bar keeps only the filters; the timeline, notify and settings buttons live in the menu
    assert browser.js("document.querySelector('#filters #bView, #filters #bNotify, header > #bSettings')") is None
    browser.js("(() => { document.getElementById('bMenu').focus(); return 1; })()")
    browser.run("press", "Enter")
    assert browser.js("document.getElementById('menu').hidden") is False
    assert browser.js("document.getElementById('bMenu').getAttribute('aria-expanded')") == "true"
    assert browser.js("document.activeElement.id") == "bView"  # the first item has focus
    browser.run("press", "ArrowDown")
    assert browser.js("document.activeElement.id") == "bNotify"
    browser.run("press", "ArrowUp")
    browser.run("press", "End")
    assert browser.js("document.activeElement.id") == "bSettings"
    keep_shot(browser, "more-menu.png")
    browser.run("press", "Escape")
    assert browser.js("document.getElementById('menu').hidden") is True
    assert browser.js("document.activeElement.id") == "bMenu"  # Escape gives focus back
    browser.js("(() => { document.getElementById('bMenu').click(); return 1; })()")
    browser.run("press", "Home")
    browser.run("press", "Enter")  # timeline
    assert browser.wait("document.getElementById('timeline').hidden === false")
    assert browser.js("document.getElementById('menu').hidden") is True
    assert console_errors(browser) == 0


def test_attention_strip_lists_failed_then_blocked_and_opens_the_panel(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    rows = browser.js("Array.from(document.querySelectorAll('#attn .arow')).map(r => r.querySelector('.st').textContent)")
    assert rows == ["failed", "failed", "failed", "failed", "blocked"]  # failed first, at most 5, no +N more for exactly 5
    assert browser.js("document.querySelector('#attn .more')") is None
    first = browser.js("document.querySelector('#attn .arow').textContent")
    assert "exit" in first  # the reason: the exit meaning
    assert "guard" in browser.js("document.querySelector('#attn .arow:last-of-type').textContent")
    browser.js("(() => { document.querySelector('#attn .arow').focus(); return 1; })()")
    browser.run("press", "Enter")
    assert browser.wait("document.getElementById('panel').classList.contains('open')")
    assert browser.js("document.getElementById('pState').className") == "failed"
    assert browser.js("document.getElementById('attn').hidden") is False
    assert console_errors(browser) == 0


def test_attention_strip_is_hidden_and_the_page_is_quiet_when_nothing_is_wrong(browser, tmp_path):
    store = StubS3()
    running_job(store, J1, log="old line\n")
    srv = office.make_server(store, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        open_page(browser, f"http://127.0.0.1:{srv.server_address[1]}/?token=tok")
        browser.wait("document.querySelectorAll('.note').length > 0")
        assert browser.js("document.getElementById('attn').hidden") is True
        assert browser.js("document.getElementById('health').hidden") is True  # no problem: no session line
        assert browser.js("document.getElementById('hint').hidden") is True
        # one repo and no batch: those two filters would only be noise
        assert browser.js("document.getElementById('lRepo').hidden") is True and browser.js("document.getElementById('lBatch').hidden") is True
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_the_strip_of_the_stub_page_shows_its_one_failed_job(browser, base):
    open_page(browser, f"{base}/?token=tok")
    browser.wait("document.querySelectorAll('.note').length > 0")
    assert browser.js("Array.from(document.querySelectorAll('#attn .arow .st')).map(n => n.textContent)") == ["failed"]


def test_the_legend_has_four_lines_and_closes_on_escape(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    assert browser.js("document.getElementById('legend').hidden") is True
    browser.js("(() => { document.getElementById('bHelp').click(); return 1; })()")
    assert browser.js("document.getElementById('legend').hidden") is False
    assert browser.js("document.querySelectorAll('#legend li').length") == 4
    keep_shot(browser, "legend.png")
    browser.run("press", "Escape")
    assert browser.js("document.getElementById('legend').hidden") is True
    assert browser.js("document.activeElement.id") == "bHelp"
    assert browser.js("document.querySelector('.tour, #tour')") is None  # no tour opens by itself
