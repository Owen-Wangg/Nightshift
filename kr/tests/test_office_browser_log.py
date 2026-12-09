# ruff: noqa: F811
"""The live log of kr office in Chromium: pausing, job switches and hidden tabs. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import threading
import time

import pytest
from test_office import BUCKET, DEV, J1, J2, running_job
from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    DelayS3,
    base,
    browser,
    count_requests,
    hits,
    open_page,
    pytestmark,
    s3,
)

from kiro_remote import office


@pytest.fixture
def running_base():
    """Two running jobs with different log text, for the log polling tests."""
    store = DelayS3()
    for job, text in ((J1, "alpha-line\n"), (J2, "beta-line\n")):
        running_job(store, job, log=text)
    srv = office.make_server(store, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield store, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    thread.join(5)
    assert not thread.is_alive(), "the server thread did not stop"


def click_note(browser, short: str) -> None:
    browser.wait(f"Array.from(document.querySelectorAll('.note')).some(n => n.textContent.includes('{short}'))")
    browser.js(f"(() => {{ Array.from(document.querySelectorAll('.note')).find(n => n.textContent.includes('{short}')).click(); return 1; }})()")


def test_a_paused_log_keeps_its_view_while_polls_bring_new_text(browser, running_base):
    store, url = running_base
    open_page(browser, f"{url}/?token=tok")
    click_note(browser, J1[-4:])
    browser.wait("document.getElementById('term').textContent.includes('alpha-line')")
    count_requests(browser)
    browser.js("(() => { document.getElementById('lPause').click(); return 1; })()")
    frozen = browser.js("document.getElementById('term').textContent")
    store.put(J1, "output.log", "alpha-line\nnew-line\n")
    start = hits(browser, "/log")
    browser.wait(f"window.__hits.filter(u => u.includes('/log')).length >= {start + 2}", seconds=30)  # polls ran after the text changed
    assert browser.js("document.getElementById('term').textContent") == frozen  # paused: the view stays
    browser.js("(() => { document.getElementById('lPause').click(); return 1; })()")
    browser.wait("document.getElementById('term').textContent.includes('new-line')")  # the kept text shows on resume


def test_switching_jobs_mid_request_never_shows_the_old_jobs_log(browser, running_base):
    store, url = running_base
    open_page(browser, f"{url}/?token=tok")
    count_requests(browser)
    store.delays[f"{J1}/output.log"] = 1.5
    browser.wait(f"['{J1[-4:]}', '{J2[-4:]}'].every(k => Array.from(document.querySelectorAll('.note')).some(n => n.textContent.includes(k)))")
    # both clicks in one call: on a loaded machine two calls can be further apart than the slow read, and the first job would poll again
    browser.js(f"(() => {{ for (const k of ['{J1[-4:]}', '{J2[-4:]}']) Array.from(document.querySelectorAll('.note')).find(n => n.textContent.includes(k)).click(); return 1; }})()")
    browser.wait("document.getElementById('term').textContent.includes('beta-line')")
    end = time.time() + 20
    while not store.answered and time.time() < end:
        time.sleep(0.1)  # the server side of the slow read: a condition, not a guess about timing
    assert store.answered, "the slow read of the first job never happened"
    logs = hits(browser, "/log")
    browser.wait(f"window.__hits.filter(u => u.includes('/log')).length > {logs}", seconds=20)  # the page went on after the old reply
    assert "alpha-line" not in browser.js("document.getElementById('term').textContent")
    assert hits(browser, J1 + "/log") == 1  # no poll chain was left running for the first job


def test_a_hidden_tab_stops_polling_the_log_and_polls_at_once_when_shown(browser, running_base):
    _, url = running_base
    open_page(browser, f"{url}/?token=tok")
    click_note(browser, J1[-4:])
    browser.wait("document.getElementById('term').textContent.includes('alpha-line')")
    count_requests(browser)
    seen = browser.js("(() => { Object.defineProperty(document, 'hidden', { value: true, configurable: true });"
                      " document.dispatchEvent(new Event('visibilitychange')); window.__t0 = performance.now();"
                      " return window.__hits.filter(u => u.includes('/log')).length; })()")
    browser.wait("performance.now() - window.__t0 > 5000", seconds=30)  # more than two log poll periods, by the page's own clock
    assert hits(browser, "/log") == seen
    browser.js("(() => { Object.defineProperty(document, 'hidden', { value: false, configurable: true });"
               " document.dispatchEvent(new Event('visibilitychange')); return 1; })()")
    browser.wait(f"window.__hits.filter(u => u.includes('/log')).length > {seen}", seconds=5)
