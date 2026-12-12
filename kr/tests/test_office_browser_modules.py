# ruff: noqa: F811
"""The module system (window.krOffice) of kr office in Chromium: registration, events and CSS. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    STUBS,
    base,
    browser,
    console_errors,
    module_api,
    open_demo,
    pytestmark,
    s3,
    wait_frame,
)


def test_every_stub_module_registers_and_the_page_stays_quiet(browser, base, tmp_path):
    open_demo(browser, base)
    mods = browser.js("krOffice.modules()")
    assert sorted(m["name"] for m in mods) == sorted(STUBS)
    assert {m["name"]: m["state"] for m in mods} == {n: ("off" if n == "accountant" else "ok") for n in STUBS}  # the accountant is opt-in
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
    assert all(states[n] == "ok" for n in STUBS if n != "accountant")
    wait_frame(browser, 60)  # more frames: the failing draw hook must not log again
    logged = browser.js("window.__logged")
    assert sum('"boom-draw"' in m for m in logged) == 1 and sum('"boom-init"' in m for m in logged) == 1 and sum('"boom-on"' in m for m in logged) == 1
    assert browser.js("document.querySelectorAll('.note').length") == 21  # the page itself went on


def test_off_flag_switches_modules_off_and_survives_filters(browser, base):
    open_demo(browser, base, "#off=boards,Hover")
    states = {m["name"]: m["state"] for m in browser.js("krOffice.modules()")}
    assert states["boards"] == "off" and states["hover"] == "off" and states["phone"] == "ok"
    browser.js("(() => { const s = document.getElementById('fRole'); s.value = 'qa'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.wait("document.querySelectorAll('.note').length === 2")
    assert "off=boards" in browser.js("location.hash") and "role=qa" in browser.js("location.hash")  # the flag is kept


def test_the_world_is_the_office_and_has_no_annex_or_rooms(browser, base):
    open_demo(browser, base)
    module_api(browser)
    assert browser.js("window.__api.t1.world") == {"w": 800, "h": 390, "office": {"x": 0, "y": 0, "w": 800, "h": 390}}
    assert browser.js("typeof window.__api.t1.rooms") == "undefined"
    # the world fits the stage: the canvas is as wide as the stage allows and is not taller than it
    fit = browser.js("(() => { const c = document.getElementById('cv').getBoundingClientRect(), s = document.getElementById('stage').getBoundingClientRect();"
                     " return { w: c.width, h: c.height, sw: s.width, sh: s.height, ratio: c.width / c.height }; })()")
    assert abs(fit["ratio"] - 800 / 390) < 0.02 and fit["w"] <= max(fit["sw"], 800) + 1  # at most 1 CSS px per logical px: a narrow stage scrolls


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


def test_settings_dialog_has_high_contrast_and_one_switch_per_optional_module(browser, base):
    open_demo(browser, base)
    browser.js("(() => { document.getElementById('bSettings').click(); return 1; })()")
    browser.wait("document.querySelector('.kro-dialog') !== null")
    labels = browser.js("Array.from(document.querySelectorAll('.kro-dialog label')).map(l => l.textContent)")
    assert labels[0] == "High contrast" and len(labels) == 5
    assert [x.split(":")[0].split(" (")[0] for x in labels[1:]] == ["Accountant", "Daily report", "Flow blueprint", "Failure triage board"]
    boxes = browser.js("Array.from(document.querySelectorAll('.kro-dialog input[type=checkbox]')).map(b => b.checked)")
    assert boxes == [False, False, True, True, True]  # the accountant is off by default
    browser.js("(() => { document.querySelector('.kro-dialog input[type=checkbox]').click(); return 1; })()")
    assert browser.js("document.documentElement.classList.contains('kr-contrast')") is True
    assert browser.js("JSON.parse(localStorage.getItem('kr-office-pref-contrast'))") is True
    browser.js("(() => { document.querySelectorAll('.kro-dialog input[type=checkbox]')[1].click(); return 1; })()")
    assert browser.js("JSON.parse(localStorage.getItem('kr-office-pref-module-accountant'))") is True
    assert browser.js("Array.from(document.querySelectorAll('.kro-dialog button')).some(b => b.textContent === 'Open: report')") is True
    assert console_errors(browser) == 0
