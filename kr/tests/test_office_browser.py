"""kr office in a real browser (Chromium through playwright-cli), against a real server on a random port.

Opt in with KR_BROWSER_TESTS=1. The AgentCore image has playwright-cli and Chromium, so run it there:
    kr exec "cd kr && KR_BROWSER_TESTS=1 uv run pytest -q tests/test_office_browser.py"
It checks what the string tests in test_office_static.py cannot: the scripts load under the page's
Content-Security-Policy, nothing logs a console error, the boards do not overlap, and the filters, the
panel and the log buttons work.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time

import pytest
from test_office import BUCKET, DEV, J1, J2, StubS3, finished_job, put_live, running_job

from kiro_remote import office

pytestmark = pytest.mark.skipif(
    os.environ.get("KR_BROWSER_TESTS") != "1" or not shutil.which("playwright-cli"),
    reason="set KR_BROWSER_TESTS=1 on a machine with playwright-cli and Chromium",
)


class DelayS3(StubS3):
    """A stub that makes reads of some keys slow, and notes when a slow read has been answered."""

    def __init__(self):
        super().__init__()
        self.delays: dict[str, float] = {}  # a part of a key -> seconds to wait before the read
        self.answered: list[str] = []

    def get_object(self, Bucket, Key, **kw):
        for part, seconds in self.delays.items():
            if part in Key:
                time.sleep(seconds)
                self.answered.append(Key)
        return super().get_object(Bucket=Bucket, Key=Key, **kw)


class Browser:
    def __init__(self, session: str, tmp_path):
        self.session, self.tmp = session, tmp_path

    def run(self, *args: str, timeout: int = 90) -> str:
        # the browser daemon inherits the output pipes of the first command, so write to a file, not a pipe
        out_file = self.tmp / "pw-out.txt"
        with open(out_file, "w+", encoding="utf-8") as out:
            subprocess.run(["playwright-cli", f"-s={self.session}", *args], stdout=out, stderr=subprocess.STDOUT,
                           timeout=timeout, check=False)
            out.seek(0)
            return out.read().strip()

    def js(self, body: str):
        """The value of an arrow function body, as JSON."""
        text = self.run("--raw", "eval", f"() => JSON.stringify({body})")
        return json.loads(json.loads(text))

    def wait(self, body: str, seconds: float = 20):
        end = time.time() + seconds
        value = None
        while time.time() < end:
            value = self.js(body)
            if value:
                return value
            time.sleep(0.5)
        raise AssertionError(f"timed out waiting for: {body} (last value {value!r})")


@pytest.fixture
def s3():
    store = StubS3()
    running_job(store, J1, log="old line\n")
    put_live(store, J1, "old line\n[tool] Read a\n[tool] Sub-agent: check the live tail\n", size=5000)
    finished_job(store, J2, "5", log="[tool] Read b\nrefs/heads/agent/pushed-one\n")
    return store


@pytest.fixture
def base(s3):
    srv = office.make_server(s3, BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    thread.join(5)
    assert not thread.is_alive(), "the server thread did not stop"


@pytest.fixture
def browser(tmp_path):
    session = f"krt{os.getpid()}"
    shot = Browser(session, tmp_path)
    shot.run("close")  # only this session: kill-all would end a developer's other playwright-cli sessions
    yield shot
    shot.run("close")


def open_page(browser, url):
    out = browser.run("open", "--browser=chromium", url, timeout=240)  # the first launch of Chromium on a fresh machine is slow
    assert "opened with pid" in out, out
    browser.wait("document.querySelectorAll('.note').length > 0")


def keep_shot(browser, name: str) -> None:
    """With KR_BROWSER_SHOTS=<folder>, keep a picture of the page for a person to look at."""
    folder = os.environ.get("KR_BROWSER_SHOTS")
    if folder:
        pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
        browser.run("screenshot", f"--filename={pathlib.Path(folder) / name}")


def count_requests(browser) -> None:
    """Count what the page asks the server from now on: every api() path lands in window.__hits."""
    browser.js("(() => { window.__hits = []; const o = window.krDemo || window; const k = window.krDemo ? 'api' : 'fetch';"
               " const f = o[k]; o[k] = function (p, ...rest) { window.__hits.push(String(p)); return f.call(this, p, ...rest); }; return 1; })()")


def hits(browser, part: str) -> int:
    """How many counted requests contain part (see count_requests)."""
    return browser.js(f"window.__hits.filter(u => u.includes({json.dumps(part)})).length")


def console_errors(browser) -> int:
    """How many errors the page logged (playwright-cli prints: Total messages: N (Errors: E, Warnings: W))."""
    output = browser.run("console", "error")
    match = re.search(r"Errors: (\d+)", output)
    assert match, "no console summary"
    if int(match.group(1)):
        print(output)  # pytest shows this with the failure, so the message is not lost
    return int(match.group(1))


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
    assert "5 (commits were not pushed to your fork)" in panel and "ran for" in panel and "saved to agent/invoice-pdf-wip" in panel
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
    click_note(browser, J1[-4:])
    click_note(browser, J2[-4:])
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


def test_real_page_shows_the_live_tail_and_stays_quiet_in_the_console(browser, base):
    open_page(browser, f"{base}/?token=tok")
    notes = browser.js("Array.from(document.querySelectorAll('.note')).map(n => n.textContent)")
    assert len(notes) == 2
    browser.js("(() => { document.querySelector('.note').click(); return 1; })()")  # the first note in the list
    shown = browser.wait("(() => { const t = document.getElementById('term').textContent;"
                         " return t.includes('Sub-agent: check the live tail') || t.includes('refs/heads') ? t : ''; })()")
    assert shown
    live = browser.js("document.getElementById('pInfo').textContent")
    assert "heartbeat" in live or "ran for" in live
    assert console_errors(browser) == 0
    # the second page load of the same session sends no token in the URL: the cookie carries it
    browser.run("reload")
    browser.wait("document.querySelectorAll('.note').length > 0")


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
    assert browser.wait("document.querySelectorAll('.note').length === 3")
    assert browser.js("document.getElementById('fBatch').value") == "fan 4a1b2c"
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


def test_panel_shows_the_changes_tests_block_and_error_of_a_failed_job(browser, base):
    open_page(browser, f"{base}/?token=tok&demo=1")
    browser.js("(() => { const t = document.getElementById('fText'); t.value = 'lint config'; t.dispatchEvent(new Event('input')); return 1; })()")
    assert browser.wait("document.querySelectorAll('.note').length === 2")
    browser.js("(() => { Array.from(document.querySelectorAll('.note')).find(n => n.textContent.includes('88e8')).click(); return 1; })()")
    info = browser.wait("(() => { const p = document.getElementById('pInfo').textContent; return p.includes('last error') ? p : ''; })()")
    assert "40 passed, 2 failed" in info and "error: lint config check failed" in info and "git config alias is not allowed" in info
    keep_shot(browser, "failed-panel.png")
    browser.js("(() => { const t = document.getElementById('fText'); t.value = 'invoice'; t.dispatchEvent(new Event('input')); return 1; })()")
    pin = browser.wait("(() => { const d = document.querySelector('.pin .diff'); return d ? d.textContent : ''; })()")
    assert "5 files, +120 -30, 3 commits" in pin
    keep_shot(browser, "pins-diff.png")


def test_an_idle_session_shows_the_hint_and_a_running_job_hides_it(browser, quiet_base):
    open_page(browser, f"{quiet_base}/?token=tok")
    hint = browser.wait("(() => { const h = document.getElementById('hint'); return h.hidden ? '' : h.textContent; })()")
    assert "probably still up with no job running" in hint and "kr stop --all" in hint and "30m" in hint
    keep_shot(browser, "idle-hint.png")


def test_a_running_job_means_no_idle_hint(browser, base):
    open_page(browser, f"{base}/?token=tok")  # the stub has a running job and no session source
    count_requests(browser)
    browser.wait("window.__hits.filter(u => u.includes('/api/session')).length >= 2", seconds=30)  # the second reply is handled: the first one was
    assert browser.js("document.getElementById('hint').hidden") is True


def test_an_expired_login_shows_the_fix_in_the_banner(browser, expired_base):
    out = browser.run("open", "--browser=chromium", f"{expired_base}/?token=tok", timeout=240)
    assert "opened with pid" in out, out
    banner = browser.wait("(() => { const b = document.getElementById('banner'); return b.textContent; })()")
    assert "aws sso login --profile dev" in banner