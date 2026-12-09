# ruff: noqa: F811
"""Regions, camera and the panel of kr office in Chromium: mouse and keyboard. (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    click_logical,
    keep_shot,
    module_api,
    open_demo,
    pytestmark,
    s3,
)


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
