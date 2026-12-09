"""kr office in a real browser (Chromium through playwright-cli), against a real server on a random port.

Opt in with KR_BROWSER_TESTS=1. The AgentCore image has playwright-cli and Chromium, so run it there:
    kr exec "cd kr && KR_BROWSER_TESTS=1 uv run pytest -q tests/test_office_browser*.py"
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
from importlib import resources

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


# ------------------------------------------------------------------ the module system (window.krOffice)
# every office_static/m-NAME.js is a module, so a new file needs no edit here
STUBS = sorted(p.name[2:-3] for p in resources.files("kiro_remote").joinpath("office_static").iterdir() if p.name.startswith("m-") and p.name.endswith(".js"))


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


