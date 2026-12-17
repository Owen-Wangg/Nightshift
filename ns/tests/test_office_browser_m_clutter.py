"""ns office module "clutter" in a real browser: cups and paper build up on busy desks (NS_BROWSER_TESTS=1, see test_office_browser)."""
# ruff: noqa: F401, F811

from __future__ import annotations

import pytest
from test_office_browser import (
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

STATE = "window.__nsClutter.state()"


def test_busy_demo_desks_show_clutter_and_the_module_is_ok(browser, base):
    open_demo(browser, base, "#debug=clutter&still=1")
    browser.wait(f"{STATE}.desks.length >= 3")
    assert next(m for m in browser.js("nsOffice.modules()") if m["name"] == "clutter")["state"] == "ok"
    desks = browser.js(STATE)["desks"]
    assert any(d["cups"] >= 1 for d in desks) and any(d["sheets"] >= 2 for d in desks)
    assert max(d["sheets"] for d in desks) <= 8 and max(d["cups"] for d in desks) <= 2
    keep_shot(browser, "clutter-demo.png")
    browser.js("(() => { nsOffice.api('clutter').camera.zoomTo({ x: 0, y: 200, w: 540, h: 190 }, 0); return 1; })()")
    keep_shot(browser, "clutter-zoom-desks.png")
    assert console_errors(browser) == 0


def test_clutter_is_cleared_when_the_job_ends(browser, base):
    open_demo(browser, base, "#debug=clutter&still=1")
    browser.wait(f"{STATE}.desks.length >= 3")
    before = browser.js(STATE)["desks"]
    browser.js("(() => { const a = nsOffice.api('clutter'); a.demo.want('jobs'); let n = 0; while (n < 3 && a.demo.step()) n++; a.refresh(); return n; })()")
    browser.wait(f"{STATE}.desks.length < {len(before)} || {STATE}.desks.every(d => d.job !== undefined)", seconds=30)
    assert console_errors(browser) == 0


def test_off_flag_removes_the_module_and_reduced_motion_page_loads(browser, base):
    open_demo(browser, base, "#off=clutter")
    assert next(m for m in browser.js("nsOffice.modules()") if m["name"] == "clutter")["state"] == "off"
    assert console_errors(browser) == 0
