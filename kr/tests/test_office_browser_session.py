# ruff: noqa: F811
"""Batches, the idle hint and an expired login of kr office in Chromium. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import threading

import pytest
from test_office import BUCKET, DEV, J2, StubS3, finished_job
from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    count_requests,
    keep_shot,
    open_page,
    pytestmark,
    s3,
)

from kiro_remote import office


@pytest.fixture
def quiet_base():
    """Only finished jobs, and a session record that says one session is probably still up."""
    done = StubS3()
    finished_job(done, J2, "0")
    rows = {"sessions": [{"id": "s" * 40, "probably_alive": True, "idle_seconds": 1800, "current": True}], "idle_timeout": 3600}
    srv = office.make_server(done, BUCKET, DEV, port=0, token="tok", sessions=lambda: rows)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    thread.join(5)
    assert not thread.is_alive(), "the server thread did not stop"


@pytest.fixture
def expired_base():
    from botocore.exceptions import SSOTokenLoadError
    broken = StubS3()
    broken.error = SSOTokenLoadError(error_msg="The SSO session has expired")
    srv = office.make_server(broken, BUCKET, DEV, port=0, token="tok", profile="dev")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    thread.join(5)
    assert not thread.is_alive(), "the server thread did not stop"


def test_batch_chips_filter_and_the_timeline_lists_the_same_jobs(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    chips = browser.js("Array.from(document.querySelectorAll('.bchip')).map(b => b.textContent)")
    assert any(c.startswith("fan 4a1b2c: 0 of 3 done") for c in chips) and any(c.startswith("flow release: 0 of 2") for c in chips)
    browser.js("(() => { Array.from(document.querySelectorAll('.bchip')).find(b => b.textContent.startsWith('fan')).click(); return 1; })()")
    assert browser.wait("window.__shown().length === 3")
    assert "batch=fan" in browser.js("decodeURIComponent(location.hash)")  # the chip is the batch filter, and the address keeps it
    assert browser.js("document.querySelector('.bchip[aria-pressed=true]').textContent").startswith("fan 4a1b2c")
    browser.js("(() => { document.getElementById('bView').click(); return 1; })()")
    assert browser.wait("document.getElementById('timeline').hidden === false && document.querySelectorAll('.tl-row').length === 3")
    assert browser.js("document.getElementById('stage').style.display") == "none"
    keep_shot(browser, "timeline.png")
    rows_before = browser.js("Array.from(document.querySelectorAll('.tl-row')).map(r => r.title)")
    count_requests(browser)
    browser.js("(() => { document.querySelector('.tl-row').dataset.mark = 'kept'; return 1; })()")
    is_list = "u => u === '/api/jobs' || u.startsWith('/api/jobs?')"  # the list poll, with or without a query
    polls = browser.js(f"window.__hits.filter({is_list}).length")
    browser.wait(f"window.__hits.filter({is_list}).length >= {polls + 1}", seconds=30)  # a poll ran: the rows are kept
    assert browser.js("document.querySelector('.tl-row').dataset.mark") == "kept"
    assert len(rows_before) == 3
    widths = browser.js("Array.from(document.querySelectorAll('.tl-bar')).map(b => parseFloat(b.style.width) > 0)")
    assert all(widths)
    browser.js("(() => { document.querySelector('.tl-row').click(); return 1; })()")
    assert browser.wait("document.getElementById('panel').classList.contains('open') && document.querySelector('.tl-row.sel') !== null")
    browser.js("(() => { document.getElementById('bView').click(); return 1; })()")
    assert browser.wait("document.getElementById('timeline').hidden === true")
    assert console_errors(browser) == 0


CHIP = "document.getElementById('kroHealth')"


def test_an_idle_session_names_the_problem_in_the_chip_and_the_dialog_says_more(browser, quiet_base):
    open_page(browser, f"{quiet_base}/?token=tok")
    chip = browser.wait(f"(() => {{ const c = {CHIP}; return c && c.textContent !== 'ALL OK' && c.textContent !== 'health: ?' ? c.textContent : ''; }})()")
    assert chip == "session billed, no jobs running"  # the problem in words, not a command
    assert browser.js("document.getElementById('hint') === null && document.getElementById('health') === null") is True
    keep_shot(browser, "idle-chip.png")
    browser.js(f"(() => {{ {CHIP}.click(); return 1; }})()")
    text = browser.wait("(() => { const d = document.querySelector('.kro-dialog'); return d ? d.textContent : ''; })()")
    assert "kr stop" in text and "30 min" in text and "billed until it ends" in text


def test_a_running_job_means_no_session_warning(browser, base):
    open_page(browser, f"{base}/?token=tok")  # the stub has a running job and no session source
    browser.wait(f"{CHIP} && {CHIP}.textContent === 'ALL OK'")


def test_an_expired_login_shows_the_fix_in_the_banner(browser, expired_base):
    out = browser.run("open", "--browser=chromium", f"{expired_base}/?token=tok", timeout=240)
    assert "opened with pid" in out, out
    banner = browser.wait("(() => { const b = document.getElementById('banner'); return b.textContent; })()")
    assert "aws sso login --profile dev" in banner
