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


def test_header_state_counts_match_the_tab_title_and_the_loaded_jobs(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    counts = browser.js(COUNTS)
    assert counts["running"] > 0 and counts["failed"] > 0 and counts["blocked"] > 0 and counts["done"] > 0
    title = browser.js("document.title")
    for key in ("running", "blocked", "failed"):
        assert f"{counts[key]} {key}" in title
    assert sum(counts.values()) == browser.js("window.__shown().length")  # the chips count every loaded job once
    assert browser.js("document.getElementById('wbTotal') === null && document.getElementById('cols') === null")  # no task board
    assert browser.js("document.getElementById('dev').textContent").startswith("developer: ")
    assert browser.js("document.getElementById('stats')") is None  # the median and longest line is gone
    assert console_errors(browser) == 0


def test_a_header_count_sets_and_clears_the_state_filter(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { document.querySelector('#counts button[data-state=failed]').click(); return 1; })()")
    assert browser.wait("window.__shown().length === 4")
    assert "4 of 21 jobs match" in browser.js("document.getElementById('fInfo').textContent")
    assert browser.js("document.querySelector('#counts button[data-state=failed]').getAttribute('aria-pressed')") == "true"
    assert "state=failed" in browser.js("location.hash")
    browser.js("(() => { document.querySelector('#counts button[data-state=failed]').click(); return 1; })()")
    assert browser.wait("window.__shown().length === 21")


def test_more_menu_holds_the_extra_buttons_and_works_from_the_keyboard(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    assert browser.js("document.getElementById('menu').hidden") is True
    # the filter bar keeps only the filters; the timeline, notify and settings buttons live in the menu
    assert browser.js("document.querySelector('#filters #bView, #filters #bNotify, #filters #bContrast')") is None
    browser.js("(() => { document.getElementById('bMenu').focus(); return 1; })()")
    browser.run("press", "Enter")
    assert browser.js("document.getElementById('menu').hidden") is False
    assert browser.js("document.getElementById('bMenu').getAttribute('aria-expanded')") == "true"
    assert browser.js("document.activeElement.id") == "bView"  # the first item has focus
    browser.run("press", "ArrowDown")
    assert browser.js("document.activeElement.id") == "bNotify"
    browser.run("press", "ArrowUp")
    browser.run("press", "ArrowDown")
    browser.run("press", "ArrowDown")
    assert browser.js("document.activeElement.id") == "bContrast"
    browser.run("press", "End")
    assert browser.js("document.activeElement.id") == "bContrast"  # "load older jobs" is hidden while the server has no more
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
        browser.wait("window.__shown().length > 0")
        assert browser.js("document.getElementById('attn').hidden") is True
        assert browser.js("document.getElementById('health') === null && document.getElementById('hint') === null")  # one chip, no bars
        assert browser.js("document.getElementById('lRepo').hidden") is True  # one repo: that filter would only be noise
        assert browser.js("document.getElementById('fState') === null && document.getElementById('fBatch') === null")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_the_strip_of_the_stub_page_shows_its_one_failed_job(browser, base):
    open_page(browser, f"{base}/?token=tok")
    browser.wait("window.__shown().length > 0")
    assert browser.js("Array.from(document.querySelectorAll('#attn .arow .st')).map(n => n.textContent)") == ["failed"]


def test_the_legend_has_five_lines_and_closes_on_escape(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    assert browser.js("document.getElementById('legend').hidden") is True
    browser.js("(() => { document.getElementById('bHelp').click(); return 1; })()")
    assert browser.js("document.getElementById('legend').hidden") is False
    assert browser.js("document.querySelectorAll('#legend li').length") == 5
    keys = browser.js("document.querySelector('#legend li:last-child').textContent")
    assert "j/k" in keys and "1-9" not in keys
    legend = browser.js("document.getElementById('legend').textContent")
    assert "DONE shelf" in legend and "HELP DESK" in legend and "GUARD" in legend and "STALE" in legend and "Ops racks" in legend and "vacant" not in legend
    keep_shot(browser, "legend.png")
    browser.js("(() => { document.getElementById('bLegendClose').focus(); return 1; })()")  # focus inside the legend goes back to ? on Escape
    browser.run("press", "Escape")
    assert browser.js("document.getElementById('legend').hidden") is True
    assert browser.js("document.activeElement.id") == "bHelp"
    assert browser.js("document.querySelector('.tour, #tour')") is None  # no tour opens by itself


# ------------------------------------------------------------------ stage D: the bugs of the QA review (docs/research/office-r2-qa.md)
import contextlib
import json
import time


def FAILED_SPEC(n):
    return {"mode": "run", "prompt": f"Task number {n}", "repo": {"slug": "o/r"}}

ROWS = "Array.from(document.querySelectorAll('#attn .arow .st')).map(n => n.textContent)"


def _jid(minute: int, tag: str) -> str:
    return f"j20261203-22{minute:02d}00-{tag}"


@contextlib.contextmanager
def served(store):
    srv = office.make_server(store, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def mixed_store(failed=6, blocked=3, stale=0):
    store = StubS3()
    for n in range(failed):
        job = _jid(n, f"a{n:03x}")
        store.put(job, "spec.json", json.dumps(FAILED_SPEC(n)))
        store.put(job, "exit_code", "1")
        store.put(job, "started_at", "2026-12-03T22:57:37Z")
        store.put(job, "output.log", "x\n")
    for n in range(blocked):
        job = _jid(20 + n, f"b{n:03x}")
        running_job(store, job, log="x\nkr-guard BLOCKED: git push to main\n", spec=FAILED_SPEC(100 + n))
    for n in range(stale):
        job = _jid(40 + n, f"c{n:03x}")
        store.put(job, "spec.json", json.dumps(FAILED_SPEC(200 + n)))
        store.put(job, "heartbeat", "1")
        store.put(job, "started_at", "2026-12-03T22:57:37Z")
        store.put(job, "output.log", "x\n")
    return store


def test_a_page_opened_with_view_timeline_in_the_hash_boots(browser, base):  # finding 1 (HIGH)
    open_page(browser, f"{base}/?token=tok#view=timeline")
    assert browser.wait("document.getElementById('timeline').hidden === false")
    counts = browser.js(COUNTS)
    assert sum(counts.values()) > 0  # the counts filled in: the script did not stop at the hash
    assert "view=timeline" in browser.js("location.hash")
    assert console_errors(browser) == 0


def test_plus_n_more_names_the_kinds_and_shows_every_job_that_needs_attention(browser):  # finding 2
    with served(mixed_store(6, 3, 1)) as url:
        open_page(browser, f"{url}/?token=tok")
        assert browser.js(ROWS) == ["failed"] * 5
        assert browser.js("document.querySelector('#attn .more').textContent") == "+5 more: 1 failed, 3 blocked, 1 stale"
        browser.js("(() => { document.querySelector('#attn .more').click(); return 1; })()")
        assert browser.wait("document.getElementById('fInfo').textContent === '10 of 10 jobs match'")  # failed, blocked and stale together
        assert "state=attention" in browser.js("location.hash")
        assert browser.js("document.querySelector('#attn .more').getAttribute('aria-pressed')") == "true"
        browser.js("(() => { document.querySelector('#attn .more').click(); return 1; })()")  # a second click clears it
        assert browser.wait("document.getElementById('fInfo').textContent === ''")
        assert "state=" not in browser.js("location.hash")


def test_plus_n_more_of_one_kind_keeps_its_short_label(browser):
    with served(mixed_store(8, 0, 0)) as url:
        open_page(browser, f"{url}/?token=tok")
        assert browser.js("document.querySelector('#attn .more').textContent") == "+3 more failed"


def test_stale_jobs_rank_after_failed_and_blocked_and_count_in_the_tab_title(browser):  # finding 3
    with served(mixed_store(1, 1, 1)) as url:
        open_page(browser, f"{url}/?token=tok")
        assert browser.js(ROWS) == ["failed", "blocked", "stale"]
        assert "no heartbeat" in browser.js("document.querySelector('#attn .arow:last-of-type .why').textContent")
        assert "1 stale" in browser.js("document.title")


def test_when_the_api_is_down_the_strip_and_counts_dim_and_the_chip_says_offline(browser, base):  # finding 4
    open_page(browser, f"{base}/?token=tok")
    browser.wait("document.querySelector('#attn') && !document.getElementById('attn').hidden")
    assert browser.js("getComputedStyle(document.getElementById('attn')).opacity") == "1"
    browser.js("""(() => { const real = window.fetch, t0 = Date.now(); Date.now = () => t0 + 600000 + (performance.now() | 0);
      window.fetch = (u, ...a) => String(u).includes('/api/jobs') ? Promise.reject(new Error('down')) : real(u, ...a); return 1; })()""")
    browser.wait("document.querySelector('main').classList.contains('stale')", seconds=40)
    assert browser.wait("getComputedStyle(document.getElementById('attn')).opacity < 1 && getComputedStyle(document.getElementById('counts')).opacity < 1")
    assert browser.wait("document.getElementById('kroHealth').textContent === 'OFFLINE'")


def test_narrow_window_strip_rows_have_two_lines_at_most_three_and_the_legend_hangs_under_the_header(browser):  # findings 5
    with served(mixed_store(6, 0, 0)) as url:
        open_page(browser, f"{url}/?token=tok")
        browser.run("resize", "420", "800")
        time.sleep(0.5)
        assert browser.wait("document.querySelectorAll('#attn .arow').length === 3")
        assert browser.js("document.querySelector('#attn .more').textContent") == "+3 more failed"
        assert browser.js("getComputedStyle(document.querySelector('#attn .why')).display") == "none"
        assert "exit" in browser.js("document.querySelector('#attn .arow').title")  # the reason is in the title
        assert browser.js("(() => { const r = document.querySelector('#attn .arow'), t = r.querySelector('.task').getBoundingClientRect(), w = r.querySelector('.who').getBoundingClientRect(); return t.top >= w.bottom - 1; })()")
        browser.js("(() => { document.getElementById('bHelp').click(); return 1; })()")
        assert browser.js("document.getElementById('legend').getBoundingClientRect().top >= document.querySelector('header').getBoundingClientRect().bottom - 1")
        assert browser.js("document.getElementById('legend').getBoundingClientRect().bottom <= window.innerHeight")
        browser.js("(() => { document.getElementById('bLegendClose').click(); return 1; })()")
        assert browser.js("document.getElementById('legend').hidden") is True


def test_high_contrast_covers_the_strip_menu_legend_banner_chips_and_zero_counts(browser):  # finding 7 of the review
    with served(mixed_store(1, 0, 0)) as url:
        open_page(browser, f"{url}/?token=tok")
        browser.wait("!document.getElementById('attn').hidden && document.getElementById('kroHealth')")
        browser.js("(() => { document.getElementById('bContrast').click(); return 1; })()")
        for sel in ("#attn", "#menu", "#legend", "#banner", "#kroHealth", "#counts button.cnt"):
            assert browser.js(f"getComputedStyle(document.querySelector({sel!r})).backgroundColor") == "rgb(0, 0, 0)", sel
        assert browser.js("getComputedStyle(document.querySelector('#menu button')).borderTopColor") == "rgb(255, 235, 59)"
        assert browser.js("getComputedStyle(document.querySelector('#counts button.cnt.zero')).opacity") == "1"


def test_a_hash_edited_in_the_open_tab_applies_the_filters(browser, base):  # finding 8
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { location.hash = '#state=failed'; return 1; })()")
    assert browser.wait("window.__shown().length === 4")
    assert browser.js("document.querySelector('#counts button[data-state=failed]').getAttribute('aria-pressed')") == "true"
    browser.js("(() => { location.hash = ''; return 1; })()")
    assert browser.wait("window.__shown().length === 21")


def test_one_key_shortcuts_are_quiet_in_the_menu_and_the_legend_and_escape_keeps_the_focus(browser, base):  # finding 9
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { document.getElementById('bMenu').focus(); return 1; })()")
    browser.run("press", "Enter")
    assert browser.js("document.activeElement.id") == "bView"
    browser.run("press", "t")  # in the menu: not the timeline shortcut
    assert browser.js("document.getElementById('timeline').hidden") is True
    browser.run("press", "Escape")
    browser.js("(() => { document.getElementById('bHelp').click(); document.getElementById('bLegendClose').focus(); return 1; })()")
    browser.run("press", "t")
    assert browser.js("document.getElementById('timeline').hidden") is True
    browser.run("press", "Escape")  # focus was in the legend: it goes back to ?
    assert browser.js("document.getElementById('legend').hidden") is True and browser.js("document.activeElement.id") == "bHelp"
    browser.js("(() => { document.getElementById('bMenu').focus(); document.getElementById('bHelp').click(); document.getElementById('bMenu').focus(); return 1; })()")
    browser.run("press", "Escape")
    assert browser.js("document.getElementById('legend').hidden") is True
    assert browser.js("document.activeElement.id") == "bMenu"  # not moved to ?


def test_demo_job_ids_have_the_real_shape_and_a_job_in_the_hash_opens(browser, base):  # finding 10
    open_page(browser, f"{base}/?token=tok&demo=1")
    ids = browser.js("window.__shown().map(j => j.id)")
    assert ids and all(__import__("re").fullmatch(r"j\d{8}-\d{6}-[0-9a-f]{4,6}", i) for i in ids), ids
    open_page(browser, f"{base}/?token=tok&demo=1#job={ids[0]}")
    assert browser.wait("document.getElementById('panel').classList.contains('open')")
    assert f"job={ids[0]}" in browser.js("location.hash")
