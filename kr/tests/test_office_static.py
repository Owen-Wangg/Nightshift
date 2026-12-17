"""Static checks for the ns office page (office_static/index.html, office.js and demo.js)."""

import itertools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nightshift import office

STATIC = Path(__file__).resolve().parents[1] / "src" / "nightshift" / "office_static"
PAGE = STATIC / "index.html"


def page_text() -> str:
    """The page markup, its app script and its demo script as one text: the checks look for code, not a file."""
    return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in ("index.html", "office.js", "demo.js"))


def test_page_exists():
    assert PAGE.is_file()


def test_page_has_no_external_urls():
    assert not re.search(r"https?://", page_text())


def test_page_never_assigns_to_inner_html():
    text = page_text()
    assert not re.search(r"innerHTML\s*(\+?=|\))", text)
    assert "innerHTML" not in text and "insertAdjacentHTML" not in text


def test_page_sends_token_header():
    assert "X-Kr-Token" in page_text()


def test_page_has_boards_and_no_vacant_signs():
    text = page_text()
    for needle in ("role_source", "inferred", "links", "branch"):
        assert needle in text
    assert "drawVacantSign" not in text and "CEO: vacant" not in text  # an empty room is dimmed with its sign lit, never marked vacant


def test_page_validates_github_links_by_parsing():
    text = page_text()
    assert "new URL(" in text and "protocol !== 'https:'" in text and "'github.com'" in text
    assert "noopener noreferrer" in text


def test_page_removes_the_token_from_the_address_bar_but_keeps_it():
    text = page_text()
    assert "history.replaceState" in text and "params.delete('token')" in text
    assert "sessionStorage" not in text and 'name="kr-token" content="__KR_TOKEN__"' in text
    assert '<script nonce="__KR_NONCE__" src="/static/office.js"></script>' in text


def test_page_polls_every_five_seconds_and_pauses_when_hidden():
    text = page_text()
    assert "JOBS_POLL_MS = 5000" in text and "setTimeout(pollJobs, pollMs)" in text
    assert "setInterval(pollJobs" not in text
    assert "if (document.hidden && !(notifyOn && Date.now() - lastPollAt >= HIDDEN_POLL_MS))" in text
    assert "visibilitychange" in text


def test_log_view_keeps_one_text_node_and_a_running_length():
    text = page_text()
    assert "appendData" in text and "logLen += text.length" in text
    assert "term.textContent.length" not in text and "term.appendChild(document.createTextNode(String(d.text)))" not in text


def test_page_accessibility_hooks():
    text = page_text()
    assert 'id="termInfo" role="status" aria-live="polite"' in text
    assert "j.error" in text


def _luminance(color):
    channels = [int(color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_small_text_colours_have_4_5_to_1_contrast():
    text = page_text()
    for fg, bg in (("#9d8fb0", "#231c29"), ("#b9acc7", "#2a2230"), ("#ffffff", "#2f7f42")):
        assert _contrast(fg, bg) >= 4.5, (fg, bg)
    assert "color: #8a909a" not in text and "background: #3a8f4c" not in text


def test_desk_overlay_fits_inside_the_row_pitch():
    text = page_text()
    rows = [int(n) for n in re.search(r"const DESK_ROWS = \[([\d, ]+)\]", text).group(1).split(",")]
    band = re.search(r"DESK_OVERLAY = \{ top: (\d+), bottom: (\d+) \}", text)
    top, bottom = int(band.group(1)), int(band.group(2))
    pitch = min(b - a for a, b in itertools.pairwise(rows))
    assert pitch >= 45 and bottom - top < pitch  # the next row's overlay band starts below this one's end
    # the plate starts at slot y + 12 and is 11 high (8 px bold type, readable once scaled); icons sit beside it, centred on it
    assert top <= 12 - 3 and 12 + 11 + 3 <= bottom
    assert "const sideBySide" in text and "drawIndicators(c, t, Math.ceil(w / 2) + 4, charBase + 5)" in text
    # horizontally: icons (up to 22 px) right of the label, interns (3 x 9 px plus "+N") left of it
    xs = [int(n) for n in re.search(r"DESK_ROWS\.forEach\(y => \[([\d, ]+)\]\.forEach\(x => addSlot\('dev'", text).group(1).split(",")]
    gap = min(b - a for a, b in itertools.pairwise(xs))
    half = (13 + 0.6 * 8 * len("abcd")) / 2  # widest plate: the badge and a 4 digit short id in 8 px bold type
    right = half + int(re.search(r"Math\.ceil\(w / 2\) \+ (\d+), charBase \+ 5", text).group(1)) + 22
    left = half + int(re.search(r"x - Math\.ceil\(w / 2\) - (\d+) : x - 9", text).group(1)) + 4
    assert right + left < gap


def test_banner_is_only_rewritten_when_the_text_changes():
    text = page_text()
    assert "if (b.textContent !== msg) b.textContent = msg;" in text
    assert "b.textContent = 'API error: '" not in text


def test_log_poll_has_an_in_flight_guard():
    text = page_text()
    assert "if (logBusy === gen) return;" in text and "logBusy = gen;" in text
    assert text.count("if (logBusy === gen) logBusy = null;") == 2


def test_boards_restore_keyboard_focus_after_a_rebuild():
    text = page_text()
    assert "dataset.focusKey = 'attn:' + j.id" in text
    assert "again.focus({ preventScroll: true })" in text


def test_csp_stays_strict_and_text_is_never_html():
    from nightshift import office
    assert "default-src 'none'" in office.CSP and "connect-src 'self'" in office.CSP
    assert "unsafe-eval" not in office.CSP and "script-src {script}" in office.CSP and "script-src 'unsafe-inline'" not in office.CSP
    text = page_text()
    assert not re.search(r"\b(?:outerHTML|document\.write|eval\(|new Function)", text)


def test_page_handles_vanished_jobs_overlapping_polls_and_failed_copy():
    text = page_text()
    assert "if (selected && !jobsById.has(selected)) closePanel();" in text
    assert "if (jobsBusy) return;" in text and "AbortSignal.timeout(" in text
    assert "else if (c.leaving) {" in text and "if (job.state !== 'finished') {   // the job came back (a partial listing)" in text
    assert "ok = document.execCommand('copy');" in text and "if (!selected && !logFor) return;" in text


def test_page_counts_all_jobs_reports_hidden_ones_and_never_clips():
    text = page_text()
    assert "const counts = stateCounts();" in text and "not shown (no free desk)" in text
    assert "Math.max(DPR, Math.min(availW" in text and "overflow: auto" in text and "margin: auto" in text
    assert "position: absolute; inset: 0; z-index: 5;" in text and "inset: 40px" not in text


def test_page_manages_focus_and_labels_and_keeps_copy_status_separate():
    text = page_text()
    assert 'id="pTitle" tabindex="-1"' in text and "$('pTitle').focus(" in text and "back.focus(" in text
    assert 'role="log" aria-label="Job log"' in text and "Press 1 to 9" not in text
    assert 'id="copyInfo" role="status"' in text and "$('copyInfo').textContent = 'copied: '" in text
    assert "$('termInfo').textContent = 'copied" not in text


def test_page_skips_unchanged_board_rebuilds_and_marks_demo():
    text = page_text()
    assert "if (key === boardsKey) return;" in text and "cntBtns[k]" in text
    assert "Nightshift office (DEMO data)" in text


def test_page_has_no_inline_script_and_loads_the_demo_only_on_request():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    bodies = re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL)
    assert bodies and set(bodies) == {""}  # every tag is a src tag and none has code in it
    sources = re.findall(r'<script nonce="__KR_NONCE__" src="/static/([^"]+)"></script>', html)
    assert sources == ["office.js"] and "demo.js" not in html and office.INDEX_MODULES in html  # the server adds the modules
    served = re.findall(r'src="/static/([^"]+)"', office.render_index("tok", "n"))
    assert served[0] == "office.js" and sorted(served[1:]) == sorted(p.name for p in STATIC.glob("m-*.js"))
    app = (STATIC / "office.js").read_text(encoding="utf-8")
    assert "if (DEMO) {" in app and "/static/demo.js" in app and "demo.nonce = SCRIPT_NONCE" in app
    assert "window.krDemo = { jobs: DEMO_JOBS, api: demoApi," in (STATIC / "demo.js").read_text(encoding="utf-8")
    assert "DEMO_JOBS" not in app and "FAKE_MSGS" not in app


def need_node() -> str:
    """The node binary. Without it the test skips, or fails when KR_REQUIRE_NODE=1 (set it where Node must exist)."""
    node = shutil.which("node")
    if not node:
        if os.environ.get("KR_REQUIRE_NODE") == "1":
            pytest.fail("node is not installed but KR_REQUIRE_NODE=1")
        pytest.skip("node is not installed")
    return node


def test_scripts_are_valid_javascript():
    node = need_node()
    for name in sorted(p.name for p in STATIC.glob("*.js")):
        done = subprocess.run([node, "--check", str(STATIC / name)], check=False, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr


def test_page_has_filters_that_dim_characters_and_never_break_the_digit_shortcut():
    text = page_text()
    for needle in ('id="fRole"', 'id="fRepo"', 'id="fText"', 'role="search"',
                   "function jobMatches(j)", "const filters = {", "filterActive() && !jobMatches(c.job) ? 0.25 : 1",
                   "JSON.stringify(filters)",
                   "n + ' of ' + jobsById.size + ' jobs match'"):
        assert needle in text, needle
    assert "/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)" in text and "isTyping(document.activeElement)" in text  # typing a digit in a dropdown must not open a job


def test_notifications_are_opt_in_carry_no_task_text_and_keep_one_value_in_local_storage():
    text = page_text()
    block = text.split("function notifyChanges(")[1].split("let boardsKey")[0]
    assert "new Notification(" in block and "Notification.permission === 'granted'" in block
    assert "prompt" not in block and "summary" not in block and "last_line" not in block  # role, short id and state only
    assert "(document.hidden || !document.hasFocus())" in block and "if (!prevKeys" not in block and "prevKeys &&" in block
    assert "Notification.requestPermission()" in text and "Notify me when a job ends" in text
    uses = re.findall(r"localStorage\.(\w+)\(([^)]*)\)", text)
    # the notify switch, and the module preferences under one prefix: nothing else, above all not the token
    assert uses and all(args.startswith(("NOTIFY_KEY", "PREF_PREFIX + key")) for _, args in uses)
    assert "HIDDEN_POLL_MS = 30000" in text and "notifyOn && Date.now() - lastPollAt >= HIDDEN_POLL_MS" in text


def test_tab_title_counts_and_exit_code_meanings():
    text = page_text()
    assert "function updateTitle()" in text and "['running', 'blocked', 'failed', 'stale'].forEach" in text and "stateCounts()" in text.split("function updateTitle()")[1].split("\n}")[0]
    short = dict(re.findall(r"(\d+): '([^']+)'", re.search(r"const EXIT_SHORT = \{(.*?)\};", text).group(1)))
    assert short["5"] == "not pushed" and short["124"] == "timeout" and short["143"] == "cancelled"
    long_ = re.search(r"const EXIT_LONG = \{(.*?)\};", text, re.DOTALL).group(1)
    for code in ("0", "1", "2", "3", "4", "5", "6", "124", "130", "143"):
        assert re.search(rf"\b{code}: '", long_), code
    assert "exitShort(j.exit_code, j.mode)" in text and "exitLong(j.exit_code, j.mode)" in text


def test_an_exec_job_exit_code_is_the_command_code_not_a_kr_meaning():
    """ns exec returns the command's own exit code: exit 3 is not 'no API key' there, but 143 is still a cancel."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    text = page_text()
    block = text[text.index("const EXIT_SHORT"):text.index("function stateKey(")]
    probe = ("const r = c => [exitShort(c, 'exec'), exitLong(c, 'exec'), exitNext(c, 'exec'), exitShort(c, 'run'), exitLong(c, 'run')];"
             " console.log(JSON.stringify({ three: r(3), cancel: r(143), zero: exitLong(0, 'exec') }));")
    done = subprocess.run([node, "-e", block + probe], check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["three"][:3] == ["exit 3", "the command exited with 3", "read the end of the log (ns logs); the command failed"]
    assert out["three"][3:] == ["no key", "no API key for the engine (for kiro, run ns keys)"]  # a ns run job keeps the kr meaning
    assert out["cancel"][0] == "cancelled" and out["cancel"][1].startswith("cancelled")
    assert out["zero"] == "finished"


def test_panel_shows_clocks_result_and_copy_buttons_for_cancel_and_resume():
    text = page_text()
    for needle in ("elapsedDd = document.createElement('span')", "beatDd = j.state === 'finished' ? null : row(dl, 'heartbeat', '')", "function tickPanel()",
                   "'saved work: ' + saved", "' (from result.json)'", "row(dl, 'batch', String(j.batch))",
                   "copy('ns cancel ' + shortOf(j))", "copy('ns resume ' + shortOf(j)",
                   "$('bCancel').hidden = !live", "$('bAttach').hidden = !live", "$('bLogs').hidden = live",
                   "$('bResume').hidden = live || j.mode === 'exec'", "branch: none (nothing was pushed)"):
        assert needle in text, needle
    assert 'id="bCancel"' in text and 'id="bResume"' in text
    assert "fetch(" in text and "method:" not in text  # still read-only: only GET requests


def test_log_view_can_filter_and_copy_and_always_wraps():
    text = page_text()
    for needle in ('id="lTools"', 'id="lCopy"', "function showLog()", "const TOOL_LINE = /^\\[tool\\]|kr-guard BLOCKED|^kr: /;",
                   "logRaw.slice(-300000)", "copy(logRaw, 'the log (' + logRaw.length + ' characters)')",
                   "d.live ? 'live copy of the log, updated about once a minute'"):
        assert needle in text, needle
    assert "logNode.appendData(text); logLen += text.length;" in text  # the unfiltered, unpaused path stays incremental


def test_animation_is_capped_and_slows_down_when_nothing_moves():
    text = page_text()
    assert "FRAME_MS = 33" in text and "IDLE_FRAME_MS = 100" in text and "function busy()" in text
    assert "if (!REDUCED && now - lastDraw < (busy() ? FRAME_MS : IDLE_FRAME_MS) - 2) { requestAnimationFrame(frame); return; }" in text


def test_new_text_colours_have_4_5_to_1_contrast():
    for fg, bg in (("#b9acc7", "#231c29"), ("#d8cfe2", "#231c29"), ("#b8f0b0", "#231c29"), ("#f2ead8", "#14101a"),
                   ("#f2ead8", "#55426a")):
        assert _contrast(fg, bg) >= 4.5, (fg, bg)

def test_page_polls_the_session_record_and_leaves_the_billed_warning_to_the_chip():
    text = page_text()
    assert "api('/api/session')" in text and "updateHint" not in text and "IDLE_HINT_SECONDS" not in text
    assert 'id="hint"' not in text and 'id="health"' not in text
    chip = (STATIC / "m-helpdesk.js").read_text(encoding="utf-8")
    assert "no job running" in chip and "api.jobs().some(startedAfterReport)" in chip


def test_page_shows_the_server_message_for_a_failed_request():
    text = page_text()
    api_fn = text.split("function api(path, etag)")[1].split("/* ----")[0]
    assert "body.error.slice(0, 300)" in api_fn and "'HTTP ' + r.status" in api_fn


def test_page_has_batch_chips_that_filter_and_a_timeline_that_does_not_rebuild_every_second():
    text = page_text()
    for needle in ("function renderBatchStrip()", "b.style.setProperty('--p',", "filters.batch === name ? '' : name",
                   "function renderTimeline()", "if (!timelineOn) return;", "const key = jobs.map(j => j.id).join(',') + '|' + hiddenNote",
                   "if (timelineOn) { setTimeout(() => requestAnimationFrame(frame), 250); return; }",
                   'id="bView"', 'id="timeline"', "r.row.classList.toggle('sel', selected === j.id)"):
        assert needle in text, needle
    assert "tl-row" in text and "k-' + stateKey(j)" in text


def test_panel_and_pins_show_the_diffstat_tests_blocks_and_errors():
    text = page_text()
    for needle in ("function diffText(d)", "row(dl, 'changes', changes)", "row(dl, 'last commit',",
                   "row(dl, 'last error', String(j.error_line))", "String(j.blocked) + (j.blocked_last ? ': ' + j.blocked_last : '')",
                   "j.subagent_names.join('; ')", "parentRow(dl, String(j.resume_of))", "row(dl, 'model', String(j.model))"):
        assert needle in text, needle


def test_more_text_colours_have_4_5_to_1_contrast():
    for fg, bg in (("#f2ead8", "#256b35"), ("#f2ead8", "#3d3247"), ("#ffe9b0", "#4a3a14"), ("#e8e0d0", "#2a2230"),
                   ("#b9acc7", "#14101a"), ("#4a3a2a", "#fff8e6")):
        assert _contrast(fg, bg) >= 4.5, (fg, bg)

def test_a_stale_job_has_no_running_clock_and_does_not_keep_the_canvas_busy():
    text = page_text()
    busy = text.split("function busy()")[1].split("function frame")[0]
    assert "j.state === 'running'" in busy and "!== 'finished'" not in busy
    assert "'ran until last heartbeat '" in text and "has probably stopped" in text
    assert "if (j.state === 'stale') return '~' + fmtDur(j.elapsed);" in text  # no `late` added: the clock stops
    assert "if (j.state === 'stale' && j.elapsed !== null" in text  # the timeline bar ends at the last heartbeat


def test_the_log_of_a_stale_job_is_polled_less_often_when_it_is_quiet():
    poll = page_text().split("function pollLog(gen)")[1].split("function copy(")[0]
    assert "sj.state !== 'stale' ? 0 : Math.min(logIdle + 1, 3)" in poll
    assert "Math.min(15000, 2000 * 2 ** logIdle)" in poll
    assert "d.text ||" in poll  # new text puts the poll back to 2 s

def test_filters_view_and_job_are_kept_in_the_address_hash_and_checked_on_read():
    text = page_text()
    read = text.split("function readHash()")[1].split("function writeHash()")[0]
    for needle in ("pick('role', ROLES)", "pick('state', FILTER_STATES)", "HASH_JOB.test(", "v.length <= 200", "h.get('view') === 'timeline'"):
        assert needle in read, needle
    write = text.split("function writeHash()")[1].split("\n}")[0]
    assert "history.replaceState(" in write and "token" not in write and "pushState" not in text
    for call in ("renderTimeline(); writeHash();", "applyFilters() { renderBoards(); updateFilterInfo(); renderBatchStrip(); renderTimeline(); updateHeader(); writeHash(); }",
                 "if (jobsById.has(want)) select(want); else writeHash();"):
        assert call in text, call


def test_older_jobs_can_be_loaded_up_to_a_cap():
    text = page_text()
    for needle in ('id="bMore"', "'/api/jobs' + (query ? '?' + query : '')", "jobLimit ? 'limit=' + jobLimit : ''", "const JOBS_LIMIT_MAX = 100;",
                   "Math.min(JOBS_LIMIT_MAX, Math.max(jobLimit, jobsById.size) + 30)", "'showing ' + cnt"):
        assert needle in text, needle


def test_keys_follow_the_filters_and_escape_in_a_field_keeps_the_panel():
    text = page_text()
    assert "function navOrder() { return order.filter(id => jobMatches(" in text
    assert "chars.forEach(c => drawOverlay(c, t));" in text and "/^[1-9]$/" not in text  # no number before a desk id, no 1-9 keys
    keys = text.split("document.addEventListener('keydown'")[1].split("/* ----")[0]
    assert keys.index("isTyping(el)") < keys.index("closePanel()")  # a field handles Escape first
    assert "ev.key === '/'" in keys and "ev.key === 't'" in keys and "'j' || ev.key === 'k'" in keys
    assert keys.index("isTyping(document.activeElement)") < keys.index("ev.key === '/'")  # no shortcut while typing


def test_old_data_after_a_failed_poll_is_marked():
    text = page_text()
    for needle in ("jobsStale = !!(apiError && lastOk && Date.now() - lastOk > 3 * pollMs)", "(jobsStale ? '(stale) ' : '')",
                   "classList.toggle('stale', jobsStale)", "main.stale #world"):
        assert needle in text, needle


def test_empty_states_say_what_to_do():
    text = page_text()
    for needle in ("'No jobs for developer ' + developer + ' yet. Three steps to the first one:'", 'id="emptyMsg"', 'id="bClear"',
                   "$('bClear').hidden = !filterActive();", "'No jobs yet. Run ns doctor, then ns run \"your task\".'"):
        assert needle in text, needle


def test_timeline_says_how_many_jobs_are_hidden():
    text = page_text()
    for needle in ("byFilter + ' hidden by the filters'", "noStart + ' without a start time'", "'Not shown: ' + hiddenNote + '.'"):
        assert needle in text, needle


def test_log_search_marks_matches_with_text_nodes_and_copy_summary_omits_the_prompt():
    text = page_text()
    search = text.split("function renderMarked(")[1].split("function setLogQuery")[0]
    assert "createElement('mark')" in search and "m.textContent =" in search and "MAX_MARKS" in search
    assert "innerHTML" not in search and "RegExp" not in search  # a plain substring: no user regex
    for needle in ('id="lSearch"', 'id="lNext"', 'id="lPrev"', "setTimeout(() => setLogQuery(", "ev.shiftKey ? -1 : 1"):
        assert needle in text, needle
    summary = text.split("function summaryText(j)")[1].split("$('bSummary')")[0]
    assert ".slice(0, 120)" in summary and "j.prompt" not in summary and 'id="bSummary"' in text


def test_page_polls_slowly_when_idle_and_uses_etags():
    text = page_text()
    assert "IDLE_POLL_MS = 20000" in text and "k === 'running' || k === 'blocked'" in text
    assert "headers['If-None-Match'] = etag" in text and "r.status === 304" in text
    assert "ev.key === 'r'" in text and "refresh=1" in text


def test_canvas_reuses_its_draw_list_and_caches_text_measuring():
    text = page_text()
    # measureText appears three times: the plates (cached in labelWidths), sign() and roomSign() (room signs, once per background paint)
    assert "labelWidths" in text and "ctx.measureText" in text and text.count("measureText") == 3
    assert "items.length = 0" in text and "Array.from(chars.values())" not in text.split("function render")[1].split("drawLights(t);")[0]
    assert "if (fontCtx === target && fontSet === f) return;" in text
    assert "grayCache.size >= 2000" in text and "left.forEach(id => { if (!seen.has(id)) left.delete(id); })" in text

# ------------------------------------------------------------------ office.js run in Node (tests/office_js_harness.js)


@pytest.fixture(scope="module")
def js_run():
    node = need_node()
    harness = Path(__file__).resolve().parent / "office_js_harness.js"
    done = subprocess.run([node, str(harness), str(STATIC / "office.js")], check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_api_shapes_errors_from_the_server_message_or_the_status(js_run):
    api = js_run["api"]
    assert api["forbidden"]["error"].startswith("This link is not valid any more. Run `ns office` again")  # a 403 is the dead link, whatever the body says
    assert api["short"]["error"].startswith("This link is not valid any more")  # also a 403
    assert api["html502"]["error"] == "HTTP 502 for /api/jobs/<id>/log"  # a body that is not JSON: status and path, id and query removed
    assert api["emptyError"]["error"] == "HTTP 500 for /api/jobs"
    assert api["ok"] == {"ok": {"a": 1}}


def test_job_filters_combine_by_role_text_repo_and_batch(js_run):
    f = js_run["filters"]
    assert f["none"] == [True, True] and f["role"] == [False, True] and f["repo"] == [False, True]
    assert f["text"] == [True, False]  # case-insensitive, over id, summary and branch
    assert f["batch"] == [True, False] and f["noBatch"] == [False, True]


def test_copy_falls_back_to_exec_command_and_reports_failure(js_run):
    c = js_run["copy"]
    assert c["clipboardOk"]["events"] == ["writeText:hello"] and c["clipboardOk"]["info"] == "copied: lbl"
    assert c["noClipboard"]["events"] == ["execCommand:copy"] and c["noClipboard"]["info"] == "copied: lbl"
    assert c["clipboardRejects"]["events"] == ["writeText:hello", "execCommand:copy"]
    assert c["clipboardRejects"]["info"] == "copied: lbl"
    assert c["execFails"]["info"] == "copy failed" and c["execThrows"]["info"] == "copy failed"


def test_notifications_fire_only_when_granted_and_in_the_background(js_run):
    n = js_run["notify"]
    assert n["granted"] == [{"notification": "kr job j20260101-000000-abcd done",
                             "opts": {"body": "dev", "tag": "kr-j20260101-000000-abcd"}}]  # no prompt text in it
    assert n["focused"] == [] and n["denied"] == [] and n["unsupported"] == []
    assert js_run["storageThrows"] == "ok"  # a localStorage that throws does not stop the page


def test_counts_guard_summary_stats_and_exit_digest_are_in_the_page():
    text = page_text()
    for needle in ("cover the whole log", "last 16 KB of the log", "'guard block x'", "g.blocked + ' guard blocks'",
                   "function exitNext(code, mode)", "'what to do: '"):
        assert needle in text, needle
    assert 'id="stats"' not in text and "renderStats" not in text  # the per-role median and longest line is gone from the page
    # every exit code the digest names has a row in the troubleshooting table
    digest = text.split("const EXIT_NEXT = {")[1].split("};")[0]
    table = (Path(__file__).resolve().parents[2] / "docs" / "troubleshooting.md").read_text(encoding="utf-8")
    table = table.split("## Job exit codes", 1)[1]
    for code in re.findall(r"(?:^|[ ,{])(\d+): '", digest):
        assert f"| {code} |" in table, code


def test_health_card_batch_hints_parent_link_and_tail_labels():
    text = page_text()
    assert 'id="health"' not in text and 'id="hint"' not in text and "function healthLines()" not in text and "/api/session" in text
    for needle in ("'at least '", "(label reused?)", "BATCH_REUSE_SECONDS", "function parentRow(", "not in the loaded list",
                   "cover the whole log", "last 16 KB of the log' + (j.state === 'finished' ? '.' : ' so far.')"):
        assert needle in text, needle
    assert "innerHTML" not in text.split("function parentRow(")[1].split("let opener")[0]


def test_the_world_is_the_office_and_high_contrast_is_a_menu_toggle():
    js = (STATIC / "office.js").read_text(encoding="utf-8")
    assert "const OW = 800, H = 390;" in js and "const W = " not in js and "paintAnnex" not in js and "ROOM_DEFS" not in js
    for gone in ("OPTIONAL", "DEFAULT_OFF", "moduleWanted", "openSettings"):
        assert gone not in js, gone
    assert "prefs.get('contrast', false)" in js and "REDUCED" in js
    html = PAGE.read_text(encoding="utf-8")
    assert 'id="bContrast"' in html and 'id="bSettings"' not in html and "html.kr-contrast" in html and "kroExtras" not in html
    for gone in ("Konami", "AudioContext", "december", "SEASON"):
        assert gone.lower() not in js.lower(), gone


def test_one_function_counts_the_states_for_the_header_and_the_title():
    text = page_text()
    assert text.count("function stateCounts(") == 1
    for fn in ("function updateHeader()", "function updateTitle()"):
        assert "stateCounts(" in text.split(fn)[1].split("\n}")[0], fn
    assert "today" not in text.split("function stateCounts(")[1].split("\n}")[0]


def test_attention_strip_is_failed_first_capped_and_hidden_without_problems():
    text = page_text()
    assert "const attnMax = () => NARROW.matches ? 3 : 5;" in text and "const rank = { failed: 0, blocked: 1, stale: 2 };" in text
    assert "box.hidden = !list.length;" in text and "'+' + rest.length + ' more'" in text
    assert 'id="attn"' in text and "'attention'" in text


def test_the_more_menu_and_the_legend_are_keyboard_reachable_and_there_is_no_tour():
    text = page_text()
    for needle in ('id="menu" role="menu"', 'aria-haspopup="menu"', "ev.key === 'ArrowDown'", "ev.key === 'Home'", "closeMenu(true)", 'id="legend"'):
        assert needle in text, needle
    assert "tour" not in text.lower()
