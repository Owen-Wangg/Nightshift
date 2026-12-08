"""kr office module "compare" in Chromium (opt in with KR_BROWSER_TESTS=1, see test_office_browser.py)."""

from __future__ import annotations

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

CELLS = "Array.from(document.querySelectorAll('.kro-cmp tbody tr')).map(r => Array.from(r.children).map(c => c.textContent))"


def test_compare_two_jobs_of_a_batch_in_the_demo(browser, base):  # noqa: F811
    open_demo(browser, base, "#compare=demo")
    browser.wait("krOffice.api('compare').jobs().some(j => j.short === 'e1a1')")
    # the batch filter (what a chip sets) chooses the batch
    browser.js("(() => { const s = document.getElementById('fBatch'); s.value = 'fan 9d8e7f'; s.dispatchEvent(new Event('change')); return 1; })()")
    browser.js("(() => { document.getElementById('bCompare').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-dialog .kro-cmp table')")
    rows = {r[0]: r[1:] for r in browser.js(CELLS)}
    assert rows["diff size"] and rows["tests"] and rows["branch"] and rows["summary"] and rows["duration"] and rows["exit reason"]
    assert {"4 files, +96 -12, 2 commits", "2 files, +140 -0, 1 commit"} <= set(rows["diff size"])
    assert browser.js("document.querySelectorAll('.kro-cmp td.diff').length") > 0
    keep_shot(browser, "compare-panel.png")
    # swapping the columns swaps the cells
    browser.js("(() => { Array.from(document.querySelectorAll('.kro-cmp button')).find(b => b.textContent === 'swap').click(); return 1; })()")
    swapped = {r[0]: r[1:] for r in browser.js(CELLS)}
    assert swapped["diff size"] == rows["diff size"][::-1]
    # the dialog only copies: no link and no other request than the page's own polling
    assert browser.js("document.querySelectorAll('.kro-cmp a').length") == 0
    browser.js("(() => { document.querySelector('.kro-dialog button[aria-label=Close]').click(); return 1; })()")
    assert browser.js("!document.querySelector('.kro-dialog')")
    assert console_errors(browser) == 0


def test_compare_from_the_job_panel_starts_with_that_job(browser, base):  # noqa: F811
    open_demo(browser, base)
    browser.js("(() => { const a = krOffice.api('compare'); a.openJob(a.jobs().find(j => j.short === '77d5').id); return 1; })()")
    browser.wait("document.getElementById('panel').classList.contains('open')")
    browser.js("(() => { document.getElementById('bCompareJob').click(); return 1; })()")
    browser.wait("!!document.querySelector('.kro-cmp table')")
    assert browser.js("document.getElementById('kro-cmp-a').selectedOptions[0].textContent").startswith("77d5")
    assert console_errors(browser) == 0


def test_compare_follows_the_off_flag(browser, base):  # noqa: F811
    open_demo(browser, base, "#off=compare")
    assert browser.js("!document.getElementById('bCompare')")
    assert browser.js("krOffice.modules().find(m => m.name === 'compare').state") == "off"
