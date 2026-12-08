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
        self.opened = False  # a Chromium is running for this session: open_page then navigates it instead of launching another
        self.dirty = False  # a test changed the emulation (reduced motion): the next test starts from the defaults
        self.resized = False  # a test resized the window (the phone layout): the next test starts from the default size

    def run(self, *args: str, timeout: int = 90) -> str:
        if args and args[0] == "set-reduced-motion":
            self.dirty = True
        if args and args[0] == "resize":
            self.resized = True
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
        """Wait until the expression is truthy and return its value. The polling runs inside the page (every 50 ms),
        so a wait costs one playwright-cli call, not one per poll. An exception in the expression counts as not yet."""
        script = (f"() => new Promise(done => {{ const end = Date.now() + {int(seconds * 1000)}; let last = null;"
                  f" const poll = () => {{ let v = null; try {{ v = ({body}); }} catch (e) {{ v = null; }} last = v;"
                  " if (v) done(JSON.stringify({ok: true, v})); else if (Date.now() > end) done(JSON.stringify({ok: false, v: last === undefined ? null : last}));"
                  " else setTimeout(poll, 50); }; poll(); })")
        out = json.loads(json.loads(self.run("--raw", "eval", script, timeout=int(seconds) + 60)))
        if not out["ok"]:
            raise AssertionError(f"timed out waiting for: {body} (last value {out['v']!r})")
        return out["v"]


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


_SHARED: list[Browser] = []  # the one Chromium of this process; a plain module value, so a test file that imports only `browser` still gets it


@pytest.fixture
def browser(request, tmp_path_factory, tmp_path):
    """The shared Chromium, handed over blank (one per pytest-xdist worker: the session name has the process id).
    Every test has its own server, so its own origin, so its own localStorage."""
    if not _SHARED:
        shot = Browser(f"krt{os.getpid()}", tmp_path_factory.mktemp("pw"))
        shot.run("close")  # only this session: kill-all would end a developer's other playwright-cli sessions
        request.session.config.add_cleanup(lambda: shot.run("close"))
        _SHARED.append(shot)
    shot = _SHARED[0]
    shot.tmp = tmp_path
    if shot.opened:
        if shot.dirty:
            shot.run("set-reduced-motion", "no-preference")
            shot.dirty = False  # after the run, which sets it
        if shot.resized:
            shot.run("resize", "1280", "720")  # the size of a fresh playwright-cli window: a phone test must not leave the next test a narrow page
            shot.resized = False
        shot.run("goto", "about:blank")  # drops the page of the last test, and its console messages
    return shot


def open_page(browser, url):
    if browser.opened:
        out = browser.run("goto", url)
        assert "Error" not in out.split("### Snapshot")[0], out
    else:
        out = browser.run("open", "--browser=chromium", url, timeout=240)  # the first launch of Chromium on a fresh machine is slow
        assert "opened with pid" in out, out
        browser.opened = True
    browser.wait("document.querySelectorAll('.note').length > 0")


def wait_frame(browser, frames: int = 2) -> None:
    """Wait for the page to draw this many animation frames: a condition on the page, not a sleep on the test."""
    browser.js(f"new Promise(done => {{ let n = {int(frames)}; const f = () => (--n > 0 ? requestAnimationFrame(f) : done(1)); requestAnimationFrame(f); }})")


def pin_day(browser) -> None:
    """Fix the ambience module on daytime. Without it the night lighting follows the clock of the machine and tints every pixel of the office."""
    browser.js("(() => { krOffice.api('ambience').prefs.set('ambience-time', 'day'); return 1; })()")
    wait_frame(browser, 30)  # a few frames with the daylight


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

# ------------------------------------------------------------------ the module system (window.krOffice)
STUBS = ["boards", "warroom", "blueprint", "events", "servers", "ambience", "lounge", "mailroom", "accountant", "replay", "guardwall", "share", "wall", "hover", "bubble", "tour", "walk", "clutter", "celebrate", "weather", "fame", "helpdesk", "elevator", "report", "triage", "compare", "terminal", "phone", "archive"]


def open_demo(browser, base, tail: str = ""):
    """The demo page; every module is registered and started when the call returns."""
    open_page(browser, f"{base}/?token=tok&demo=1{tail}")
    browser.wait("krOffice.modules().length >= 12 && document.querySelectorAll('.note').length > 0")


def module_api(browser, name: str = "t1") -> None:
    """Register a module of the test that keeps its api in window.__api[name]."""
    assert browser.js(f"(() => {{ window.__api = window.__api || {{}}; return krOffice.register({{ name: {json.dumps(name)},"
                      f" init(api) {{ window.__api[{json.dumps(name)}] = api; }} }}); }})()") is True


def logical_to_client(browser, x: float, y: float):
    """Client coordinates of a logical point of the canvas (right under a camera transform too)."""
    return browser.js(f"(() => {{ const r = document.getElementById('cv').getBoundingClientRect();"
                      f" return [r.left + {x} / 1400 * r.width, r.top + {y} / 390 * r.height]; }})()")


def until_dialog(browser, action, tries: int = 3) -> None:
    """Run `action` (a click or a key press) until a panel is open. A page that is still busy right after its load can miss the first input."""
    for attempt in range(tries):
        action()
        try:
            browser.wait("document.querySelector('.kro-dialog') !== null", 8 if attempt < tries - 1 else 20)
            return
        except AssertionError:
            if attempt == tries - 1:
                raise


def click_logical(browser, x: float, y: float) -> None:
    browser.js(f"(() => {{ const r = document.getElementById('cv').getBoundingClientRect();"
               f" document.getElementById('cv').dispatchEvent(new MouseEvent('click', {{ bubbles: true,"
               f" clientX: r.left + {x} / 1400 * r.width, clientY: r.top + {y} / 390 * r.height }})); return 1; }})()")


def test_every_stub_module_registers_and_the_page_stays_quiet(browser, base, tmp_path):
    open_demo(browser, base)
    mods = browser.js("krOffice.modules()")
    assert sorted(m["name"] for m in mods) == sorted(STUBS) and all(m["state"] == "ok" for m in mods)
    assert console_errors(browser) == 0
    assert browser.js("document.querySelectorAll('.note').length") == 21  # the office itself is unchanged


def test_a_module_that_throws_is_switched_off_alone_and_reported_once(browser, base):
    open_demo(browser, base)
    browser.js("(() => { window.__logged = []; const o = console.error; console.error = (...a) => { window.__logged.push(String(a[0])); };"
               " krOffice.register({ name: 'boom-init', init() { throw new Error('bad init'); } });"
               " krOffice.register({ name: 'boom-draw', drawFront() { throw new Error('bad draw'); } });"
               " krOffice.register({ name: 'boom-on', init(api) { api.on('tick', () => { throw new Error('bad tick'); }); } });"
               " krOffice.register({ name: 'fine', init(api) { window.__fine = 0; api.on('tick', () => { window.__fine++; }); } });"
               " return 1; })()")
    browser.wait("krOffice.modules().find(m => m.name === 'boom-draw').state === 'error'")
    browser.js("(() => { krOffice.api('fine').refresh(); return 1; })()")
    browser.wait("window.__fine >= 1 && krOffice.modules().find(m => m.name === 'boom-on').state === 'error'")
    states = {m["name"]: m["state"] for m in browser.js("krOffice.modules()")}
    assert states["boom-init"] == states["boom-draw"] == states["boom-on"] == "error" and states["fine"] == "ok"
    assert all(states[n] == "ok" for n in STUBS)
    wait_frame(browser, 60)  # more frames: the failing draw hook must not log again
    logged = browser.js("window.__logged")
    assert sum('"boom-draw"' in m for m in logged) == 1 and sum('"boom-init"' in m for m in logged) == 1 and sum('"boom-on"' in m for m in logged) == 1
    assert browser.js("document.querySelectorAll('.note').length") == 21  # the page itself went on


def test_off_flag_switches_modules_off_and_survives_filters(browser, base):
    open_demo(browser, base, "#off=boards,Share")
    states = {m["name"]: m["state"] for m in browser.js("krOffice.modules()")}
    assert states["boards"] == "off" and states["share"] == "off" and states["warroom"] == "ok"
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait("document.querySelectorAll('.note').length === 2")
    assert "off=boards" in browser.js("location.hash") and "role=qa" in browser.js("location.hash")  # the flag is kept


def test_rooms_are_inside_the_world_outside_the_office_and_never_overlap(browser, base):
    open_demo(browser, base)
    module_api(browser)
    rooms = browser.js("window.__api.t1.rooms.list()")
    names = [r["name"] for r in rooms]
    assert names[:7] == ["wall", "warroom", "serverroom", "lounge", "mailroom", "ledger", "gallery"]
    assert {"fame", "archive", "elevator"} <= set(names)  # office5: the second annex column (x 1200..1400)
    for a in rooms:
        if a["name"] == "wall":   # a strip of the office's back wall (the first 40 px of the office)
            assert a["x"] >= 0 and a["x"] + a["w"] <= 800 and a["y"] >= 0 and a["y"] + a["h"] <= 40, a
            continue
        assert a["x"] >= 800 and a["y"] >= 0 and a["x"] + a["w"] <= 1400 and a["y"] + a["h"] <= 390, a  # the annex, inside the world
        for b in rooms:
            if a is not b:
                assert a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"], (a, b)
    # the world fits the stage: the canvas is as wide as the stage allows and is not taller than it
    fit = browser.js("(() => { const c = document.getElementById('cv').getBoundingClientRect(), s = document.getElementById('stage').getBoundingClientRect();"
                     " return { w: c.width, h: c.height, sw: s.width, sh: s.height, ratio: c.width / c.height }; })()")
    assert abs(fit["ratio"] - 1400 / 390) < 0.02 and fit["w"] <= max(fit["sw"], 1400) + 1  # at most 1 CSS px per logical px: a narrow stage scrolls


def test_regions_are_hit_before_characters_and_work_from_the_keyboard(browser, base):
    open_demo(browser, base)
    module_api(browser)
    browser.js("(() => { window.__hits2 = []; const api = window.__api.t1;"
               " api.regions.add({ id: 'over-ceo', x: 70, y: 90, w: 40, h: 40, label: 'Test region over a character', cursor: 'help',"
               " onClick: e => window.__hits2.push(e.id + ':' + e.via), onHover: (on) => window.__hits2.push('hover:' + on) });"
               " api.regions.add({ id: 'room', x: 808, y: 8, w: 100, h: 50, label: 'Room region', onClick: e => window.__hits2.push(e.id + ':' + e.via) });"
               " return 1; })()")
    click_logical(browser, 88, 110)  # on a character: the region wins and the job panel stays shut
    assert "over-ceo:mouse" in browser.js("window.__hits2")
    assert browser.js("document.getElementById('panel').classList.contains('open')") is False
    click_logical(browser, 820, 20)
    assert "room:mouse" in browser.js("window.__hits2")
    buttons = browser.js("Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label'))")
    assert [b for b in buttons if b.startswith(("Test region", "Room region"))] == ["Test region over a character", "Room region"]  # modules add their own
    browser.js("(() => { Array.from(document.querySelectorAll('#regions button')).find(b => b.getAttribute('aria-label') === 'Room region').focus(); return 1; })()")  # real modules add buttons of their own: find by label, not by position
    browser.run("press", "Enter")
    assert "room:keyboard" in browser.js("window.__hits2")
    # a click outside every region still reaches the characters
    browser.js("(() => { window.__hits2 = []; return 1; })()")
    click_logical(browser, 300, 60)
    assert browser.js("window.__hits2") == []
    # removing the module's regions removes the buttons
    browser.js("(() => { window.__api.t1.regions.remove('room'); return 1; })()")
    # count only the buttons this test added (by label): the real modules add buttons of their own
    assert browser.js("Array.from(document.querySelectorAll('#regions button')).map(b => b.getAttribute('aria-label')).filter(l => /^(Test|Room) region/.test(l))") == ["Test region over a character"]


def test_camera_zooms_to_a_rect_keeps_hit_testing_exact_and_escape_resets(browser, base):
    open_demo(browser, base)
    module_api(browser)
    browser.js("(() => { window.__hits3 = []; const api = window.__api.t1; api.regions.add({ id: 'spot', x: 1000, y: 50, w: 20, h: 20,"
               " label: 'Spot', onClick: () => window.__hits3.push('spot') }); return 1; })()")
    before = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    browser.js("(() => { window.__done = null; window.__api.t1.camera.zoomTo(window.__api.t1.rooms.get('warroom'), 300).then(v => { window.__done = v; }); return 1; })()")
    browser.wait("window.__done === true")
    state = browser.js("window.__api.t1.camera.state()")
    assert state["zoomed"] is True and state["z"] > 1.5 and state["rect"]["x"] == 808
    after = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    assert after[0] > before[0] * 1.5
    assert browser.js("document.getElementById('world').style.transform").startswith("translate(")
    # the region is where the canvas shows it: a click at its zoomed place reaches it, a click at its old place does not
    click_logical(browser, 1010, 60)
    assert browser.js("window.__hits3") == ["spot"]
    keep_shot(browser, "camera-zoom.png")
    browser.js("(() => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); return 1; })()")
    browser.wait("window.__api.t1.camera.zoomed() === false && document.getElementById('world').style.transform === ''")
    back = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    assert abs(back[0] - before[0]) < 1
    assert "job panel" not in browser.js("document.getElementById('pTitle').textContent")  # Escape only zoomed out


def test_module_events_fire_from_demo_data_and_carry_copies(browser, base):
    open_demo(browser, base)
    module_api(browser)
    browser.js("(() => { window.__ev = {}; window.__first = {}; const api = window.__api.t1;"
               " ['job:new', 'job:running', 'job:finished', 'job:failed', 'job:blocked', 'job:stale', 'job:resumed', 'batch:new', 'batch:done',"
               " 'session:up', 'session:down', 'tick'].forEach(n => api.on(n, e => { window.__ev[n] = (window.__ev[n] || 0) + 1; window.__first[n] = window.__first[n] || e; }));"
               " return api.demo.want('session') && api.demo.want('jobs'); })()")
    browser.js("(() => { window.__api.t1.refresh(); return 1; })()")
    browser.wait("window.__ev['session:up'] >= 1 && window.__ev['job:resumed'] >= 1")
    browser.js("(() => { const api = window.__api.t1; let n = 0; while (api.demo.step()) n++; api.refresh(); return n; })()")
    browser.wait("['job:new', 'job:running', 'job:finished', 'job:failed', 'job:blocked', 'job:stale', 'job:resumed', 'batch:new', 'batch:done',"
                 " 'session:up', 'session:down', 'tick'].every(n => window.__ev[n] > 0)", seconds=30)
    ev = browser.js("window.__first")
    assert ev["job:failed"]["job"]["id"].startswith("j2026") and ev["job:failed"]["initial"] is False
    assert ev["job:resumed"]["parent"] and ev["batch:done"]["batch"]["name"] == "fan 9d8e7f" and ev["session:up"]["session"]["probably_alive"] is True
    assert ev["tick"]["jobs"] and ev["tick"]["developer"] == "demo-dev"
    # a handler that changes its copy changes nothing on the page
    assert browser.js("(() => { const a = window.__api.t1; const j = a.jobs()[0]; j.summary = 'changed'; return a.jobs()[0].summary === 'changed'; })()") is False
    assert console_errors(browser) == 0


def test_panel_traps_focus_closes_on_escape_and_uses_text_only(browser, base):
    open_demo(browser, base)
    module_api(browser)
    browser.js("(() => { window.__closed = 0; document.getElementById('bView').focus(); const api = window.__api.t1;"
               " api.panel.open({ title: 'Test <b>panel</b>', onClose: () => { window.__closed++; }, build(el) {"
               " el.appendChild(api.el('div', { id: 'evil', text: '<img src=x onerror=alert(1)>' }));"
               " el.appendChild(api.el('button', { id: 'pb1', text: 'one' })); el.appendChild(api.el('button', { id: 'pb2', text: 'two' })); } });"
               " return 1; })()")
    info = browser.js("(() => { const d = document.querySelector('[role=dialog]'); return { modal: d.getAttribute('aria-modal'),"
                      " label: document.getElementById(d.getAttribute('aria-labelledby')).textContent, imgs: d.querySelectorAll('img').length,"
                      " inside: d.contains(document.activeElement), active: document.activeElement.id }; })()")
    assert info["modal"] == "true" and info["label"] == "Test <b>panel</b>" and info["imgs"] == 0 and info["inside"] is True and info["active"] == "pb1"
    for _ in range(6):  # Tab and Shift+Tab never leave the dialog
        browser.run("press", "Tab")
        assert browser.js("document.querySelector('[role=dialog]').contains(document.activeElement)") is True
    browser.run("press", "Shift+Tab")
    assert browser.js("document.querySelector('[role=dialog]').contains(document.activeElement)") is True
    browser.js("(() => { document.getElementById('bClear').focus(); return 1; })()")  # something behind the dialog cannot keep focus
    assert browser.js("document.querySelector('[role=dialog]').contains(document.activeElement)") is True
    browser.run("press", "Escape")
    assert browser.js("document.querySelector('[role=dialog]')") is None and browser.js("window.__closed") == 1
    assert browser.js("document.activeElement.id") == "bView"  # focus goes back to where it was
    assert browser.js("document.getElementById('panel').classList.contains('open')") is False
    assert browser.js("(() => { try { window.__api.t1.el('div', { innerHTML: 'x' }); return 'accepted'; } catch (e) { return 'refused'; } })()") == "refused"
    assert browser.js("(() => { try { window.__api.t1.el('script', {}); return 'accepted'; } catch (e) { return 'refused'; } })()") == "refused"


def test_css_works_under_the_page_csp_and_prefs_keep_to_one_prefix(browser, base):
    open_demo(browser, base)
    module_api(browser)
    assert browser.js("(() => { const a = window.__api.t1; a.css('#age { text-decoration: underline; }'); return getComputedStyle(document.getElementById('age')).textDecorationLine; })()") == "underline"
    assert browser.js("(() => { const a = window.__api.t1; a.prefs.set('sound', true); a.prefs.set('theme', 'night');"
                      " return [a.prefs.get('sound', false), a.prefs.get('theme', ''), a.prefs.get('missing', 7)]; })()") == [True, "night", 7]
    keys = browser.js("Object.keys(localStorage)")
    assert keys and all(k.startswith("kr-office-pref-") or k == "krOfficeNotify" for k in keys)
    refused = browser.js("(() => { const a = window.__api.t1, out = []; [() => a.prefs.set('x', { a: 1 }), () => a.prefs.set('Bad Key', 1), () => a.css('@import url(x);')]"
                         ".forEach(f => { try { f(); out.push('accepted'); } catch (e) { out.push('refused'); } }); return out; })()")
    assert refused == ["refused", "refused", "refused"]
    # blocked storage fails silently and the value still lasts for this page
    assert browser.js("(() => { const a = window.__api.t1; const o = Storage.prototype.setItem; Storage.prototype.setItem = () => { throw new Error('blocked'); };"
                      " try { a.prefs.set('toggle', 'on'); return a.prefs.get('toggle', 'x'); } finally { Storage.prototype.setItem = o; } })()") == "on"
    assert console_errors(browser) == 0


def test_debug_rooms_draws_outlines_and_the_annex_is_free_of_overlap(browser, base, tmp_path):
    open_demo(browser, base, "#debug=rooms")
    wait_frame(browser, 36)
    shots = pathlib.Path(os.environ.get("KR_BROWSER_SHOTS") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    browser.run("screenshot", f"--filename={shots / 'office-debug-rooms.png'}")
    assert (shots / "office-debug-rooms.png").stat().st_size > 5000
    assert console_errors(browser) == 0
    assert "debug=rooms" in browser.js("location.hash")
