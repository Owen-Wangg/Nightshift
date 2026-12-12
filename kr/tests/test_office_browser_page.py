# ruff: noqa: F811
"""The kr office page in Chromium: scripts, filters, the panel and the log buttons. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import os
import pathlib

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_page,
    pytestmark,
    s3,
)


def test_demo_page_loads_every_script_without_console_errors_and_boards_do_not_overlap(browser, base, tmp_path):
    open_page(browser, f"{base}/?token=tok&demo=1")
    info = browser.js("{title: document.title, notes: document.querySelectorAll('.note').length,"
                      " filters: !!document.getElementById('fRole'), demo: !!window.krDemo}")
    assert info["notes"] == 21 and info["filters"] and info["demo"] is True
    assert "running" in info["title"] and "DEMO" in info["title"]
    assert console_errors(browser) == 0
    boxes = browser.js("(() => { const r = id => { const b = document.getElementById(id).getBoundingClientRect();"
                       " return [b.left, b.top, b.right, b.bottom]; }; return {wb: r('wb'), pr: r('pr'), world: r('world')}; })()")
    wb, pr, world = boxes["wb"], boxes["pr"], boxes["world"]
    assert wb[2] <= pr[0] + 1 and wb[1] >= world[1] - 1 and pr[2] <= world[2] + 1 and wb[3] <= world[3]  # side by side, inside
    shots = pathlib.Path(os.environ.get("KR_BROWSER_SHOTS") or tmp_path)  # set it to keep the pictures
    shots.mkdir(parents=True, exist_ok=True)
    browser.run("screenshot", f"--filename={shots / 'office-demo.png'}")
    assert (shots / "office-demo.png").stat().st_size > 5000
    browser.js("(() => { document.querySelector('.note').click(); return 1; })()")
    browser.wait("document.getElementById('term').textContent.length > 20")
    browser.run("screenshot", f"--filename={shots / 'office-demo-panel.png'}")


def test_filters_narrow_the_boards_and_the_panel_shows_clocks_and_result(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    assert browser.wait("document.querySelectorAll('.note').length === 2")  # the two qa jobs of the demo
    assert "2 of 21 jobs match" in browser.js("document.getElementById('fInfo').textContent")
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = ''; s.dispatchEvent(new Event('change'));"
               " const t = document.getElementById('fText'); t.value = 'invoice'; t.dispatchEvent(new Event('input')); return 1; })()")
    assert browser.wait("document.querySelectorAll('.note').length === 1")
    browser.js("(() => { document.querySelector('.note').click(); return 1; })()")
    panel = browser.wait("(() => { const p = document.getElementById('pInfo').textContent;"
                         " return p.includes('exit code') ? p : ''; })()")
    assert "5 (commits were not pushed to your fork)" in panel  # the exit code lives in the collapsed details
    assert "ran for" in browser.js("document.getElementById('pRun').textContent")
    assert "saved to agent/invoice-pdf-wip" in browser.js("document.getElementById('pBranch').textContent")
    state = browser.js("document.getElementById('pState').textContent")
    assert state.startswith("failed") and "what to do" in state
    assert browser.js("document.getElementById('bCancel').hidden") is True  # finished: nothing to cancel
    assert browser.js("document.getElementById('bResume').hidden") is False
    assert console_errors(browser) == 0


def test_log_buttons_pause_filter_wrap_and_copy(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { document.querySelector('.note').click(); return 1; })()")
    browser.wait("document.getElementById('term').textContent.length > 20")
    browser.js("(() => { document.getElementById('lTools').click(); return 1; })()")
    only = browser.js("document.getElementById('term').textContent.split('\\n').filter(l => l).every(l => /^\\[tool\\]|BLOCKED|^kr: /.test(l))")
    assert only is True
    browser.js("(() => { document.getElementById('lPause').click(); return 1; })()")
    assert browser.js("document.getElementById('lPause').getAttribute('aria-pressed')") == "true"
    browser.js("(() => { document.getElementById('lWrap').click(); return 1; })()")
    assert browser.js("document.getElementById('term').classList.contains('nowrap')") is True


def test_real_page_shows_the_live_tail_and_stays_quiet_in_the_console(browser, base):
    open_page(browser, f"{base}/?token=tok")
    notes = browser.js("Array.from(document.querySelectorAll('.note')).map(n => n.textContent)")
    assert len(notes) == 2
    browser.js("(() => { document.querySelector('.note').click(); return 1; })()")  # the first note in the list
    shown = browser.wait("(() => { const t = document.getElementById('term').textContent;"
                         " return t.includes('Sub-agent: check the live tail') || t.includes('refs/heads') ? t : ''; })()")
    assert shown
    live = browser.js("document.getElementById('pInfo').textContent")
    assert "heartbeat" in live or "ran for" in browser.js("document.getElementById('pRun').textContent")
    assert console_errors(browser) == 0
    # the second page load of the same session sends no token in the URL: the cookie carries it
    browser.run("reload")
    browser.wait("document.querySelectorAll('.note').length > 0")


def test_panel_shows_the_changes_tests_block_and_error_of_a_failed_job(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { const t = document.getElementById('fText'); t.value = 'lint config'; t.dispatchEvent(new Event('input')); return 1; })()")
    assert browser.wait("document.querySelectorAll('.note').length === 2")
    browser.js("(() => { Array.from(document.querySelectorAll('.note')).find(n => n.textContent.includes('88e8')).click(); return 1; })()")
    info = browser.wait("(() => { const p = document.getElementById('pInfo').textContent; return p.includes('last error') ? p : ''; })()")
    assert "40 passed, 2 failed" in browser.js("document.getElementById('pRun').textContent")
    assert "error: lint config check failed" in info and "git config alias is not allowed" in info
    keep_shot(browser, "failed-panel.png")
    browser.js("(() => { const t = document.getElementById('fText'); t.value = 'invoice'; t.dispatchEvent(new Event('input')); return 1; })()")
    pin = browser.wait("(() => { const d = document.querySelector('.pin .diff'); return d ? d.textContent : ''; })()")
    assert "5 files, +120 -30, 3 commits" in pin
    keep_shot(browser, "pins-diff.png")


PANEL_ORDER = """(() => { const ids = ['pTitle', 'pState', 'pBranch', 'pRun', 'pBtns', 'term', 'pDetails'].map(i => document.getElementById(i));
  return ids.every((e, i) => i === 0 || (ids[i - 1].compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0); })()"""


def test_panel_order_is_title_state_branch_run_copy_log_then_collapsed_details(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { const t = document.getElementById('fText'); t.value = 'lint config'; t.dispatchEvent(new Event('input')); return 1; })()")
    browser.wait("document.querySelectorAll('.note').length === 2")
    browser.js("(() => { Array.from(document.querySelectorAll('.note')).find(n => n.textContent.includes('88e8')).click(); return 1; })()")
    browser.wait("document.getElementById('pInfo').textContent.includes('last error')")
    assert browser.js(PANEL_ORDER) is True
    assert browser.js("document.getElementById('pDetails').open") is False  # role, mode, exit code, tools: collapsed
    title = browser.js("(() => { const t = document.getElementById('pTitle'); return {text: t.textContent, clipped: t.scrollWidth > t.clientWidth + 1}; })()")
    assert len(title["text"]) > 10 and title["clipped"] is False
    # the 16 KB caveat is said once, in the details, not on every row
    assert browser.js("document.getElementById('pInfo').textContent.includes('16 KB')") is False
    assert browser.js("document.getElementById('pNote').textContent.includes('16 KB')") is True
    labels = browser.js("Array.from(document.querySelectorAll('#pBtns button')).filter(b => !b.hidden).map(b => b.textContent)")
    assert "kr logs" in labels and "summary" in labels
    assert browser.js("document.getElementById('pState').className") == "failed"
    assert console_errors(browser) == 0
