// kr-order: 250
'use strict';
// kr office module "triage": a small failure triage board on the back wall of the ops room, right of the OPS sign, above the right desk. It groups the failed jobs (finished with an exit code other than 0) by the meaning of the exit code, the same codes as
// EXIT_SHORT in office.js: guard block (6), not pushed (5), timeout (124), cancelled (143), command failure (1), setup (4) and
// other. Each group shows its count. A click, or Enter on the hidden button, zooms in and opens a dialog that lists the jobs of
// every group with their summary and buttons that COPY a command (kr logs, kr resume, kr run, kr doctor). The office is
// read-only: nothing is run. The page's filters are kept like on the task board (api.boards.matches). All job text is
// untrusted: canvas text and textContent only, and no job text ever goes into a copied command: only a job id that passed a
// strict pattern, and fixed words. The pref "triage" (default on) hides the board. The guard block group also lists the distinct guard messages (the former guard wall).
(function () {
  const BOARD = { x: 758, y: 327, w: 36, h: 30 };   // ops back wall, right of the right desk worker and the status icon over the head (x 732..750), above that desk (top y 359)
  const COLS = 4, HEAD = 8;   // seven cells in two rows of four under a header 8 px high
  const PREF = 'triage';
  const GROUPS = [
    { key: 'guard', code: 6, tag: 'GRD', title: 'Guard block', tone: 'blocked', hint: 'The guard did not start. See the [guard] ERROR line in the log, then rebuild the image.' },
    { key: 'push', code: 5, tag: 'PSH', title: 'Not pushed', tone: 'warn', hint: 'The commits are not on your fork. Resume the job and ask the agent to push.' },
    { key: 'timeout', code: 124, tag: 'TMO', title: 'Timeout', tone: 'warn', hint: 'The time limit was reached. Split the task, or resume and continue.' },
    { key: 'cancel', code: 143, tag: 'CXL', title: 'Cancelled', tone: 'stale', hint: 'The job was cancelled or stopped. Resume it to continue the same conversation.' },
    { key: 'cmd', code: 1, tag: 'CMD', title: 'Command failure', tone: 'bad', hint: 'The agent or a command returned an error. Read the end of the log, then resume.' },
    { key: 'setup', code: 4, tag: 'SET', title: 'Setup', tone: 'info', hint: 'The workspace is gone, the guard agent is missing or the GitHub token failed. Check the log and kr doctor, then start the task again.' },
    { key: 'other', code: null, tag: 'OTH', title: 'Other', tone: 'stale', hint: 'Another exit code (interrupted, killed, a signal or kr could not run it). The log tells more.' },
  ];
  const BY_CODE = {};
  GROUPS.forEach(g => { if (g.code !== null) BY_CODE[g.code] = g.key; });
  // Job ids are j + date + time + 4 to 6 hex characters (the demo ids have a 5 digit time); the repo is owner/name. Anything else is never put in a command.
  const ID = /^j\d{8}-\d{5,6}-[0-9a-f]{4,6}$/, REPO = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\/[A-Za-z0-9._-]{1,100}$/;
  const clip = (s, n) => { s = String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };

  // The distinct kr-guard block messages of the guard block group (exit 6): result.counts.guard of a finished job, else its last
  // blocked line. Text that looks like a secret is replaced before it is shown.
  const SECRET_WORD = /\b(?:gh[pousr]_|github_pat_|AKIA|ASIA|sk-|xox[abprs]-)[A-Za-z0-9_-]{4,}/g;
  const SECRET_ASSIGN = /\b(pass(?:word)?|passwd|secret|token|api[_-]?key|auth(?:orization)?)(\s*[=:]\s*|\s+)\S+/gi;
  const LONG_TOKEN = /(?=[A-Za-z0-9+/_=-]*\d)[A-Za-z0-9+/_=-]{28,}/g;
  function clean(s, max) {
    let t = typeof s === 'string' ? s : '';
    t = t.replace(/[\u0000-\u001f\u007f-\u009f]+/g, ' ').replace(/\s+/g, ' ').trim();
    t = t.replace(SECRET_WORD, '[hidden]').replace(SECRET_ASSIGN, (m, k) => k + '=[hidden]').replace(LONG_TOKEN, '[hidden]');
    return t.length > max ? t.slice(0, max - 1) + '\u2026' : t;
  }
  function guardMessages(jobs) {   // [{ msg, hint, count, jobs }] most frequent first, at most 12
    const map = new Map();
    const add = (msg, hint, count, id) => {
      if (!msg) return;
      const key = msg.toLowerCase();
      let e = map.get(key);
      if (!e) { if (map.size >= 100) return; e = { msg, hint: '', count: 0, jobs: new Set() }; map.set(key, e); }
      if (!e.hint && hint) e.hint = hint;
      e.count += count; e.jobs.add(id);
    };
    (jobs || []).forEach(j => {
      const cnt = j.result && j.result.counts;
      if (cnt && Array.isArray(cnt.guard)) cnt.guard.forEach(g => { if (g && typeof g === 'object') add(clean(g.msg, 200), clean(g.hint, 200), Math.max(1, Math.min(g.count | 0, 100000)), j.id); });
      else if (typeof j.blocked_last === 'string') add(clean(j.blocked_last, 200), '', 1, j.id);
    });
    return Array.from(map.values()).sort((a, b) => b.count - a.count || (a.msg < b.msg ? -1 : a.msg > b.msg ? 1 : 0)).slice(0, 12).map(e => ({ msg: e.msg, hint: e.hint, count: e.count, jobs: e.jobs.size }));
  }

  function groupKey(j) { return BY_CODE[j.exit_code] || 'other'; }
  // A pure function of the jobs: { guard: [job, ...], ... } in the order of GROUPS, newest first. `keep` is the page's filter.
  function group(jobs, keep) {
    const out = {};
    GROUPS.forEach(g => { out[g.key] = []; });
    (jobs || []).forEach(j => {
      if (!j || j.state !== 'finished' || j.exit_code === 0) return;
      if (keep && !keep(j)) return;
      out[groupKey(j)].push(j);
    });
    GROUPS.forEach(g => out[g.key].sort((a, b) => (String(a.id) < String(b.id) ? 1 : String(a.id) > String(b.id) ? -1 : 0)));
    return out;
  }
  // The commands to copy for a job: only fixed words and a job id that passed ID (none otherwise).
  function commands(j, key) {
    const id = String(j.id || ''), out = [];
    if (!ID.test(id)) return out;
    out.push({ label: 'logs', text: 'kr logs ' + id });
    if (key === 'setup') {
      out.push({ label: 'doctor', text: 'kr doctor' });
      out.push({ label: 'rerun', text: (REPO.test(String(j.repo || '')) ? 'kr run --repo ' + j.repo + ' ' : 'kr run ') + '"describe the task again"' });
    } else if (key === 'guard') {
      out.push({ label: 'rerun', text: (REPO.test(String(j.repo || '')) ? 'kr run --repo ' + j.repo + ' ' : 'kr run ') + '"describe the task again"' });
    } else {
      out.push({ label: 'resume', text: 'kr resume ' + id + ' "' + (key === 'push' ? 'push your commits to the fork' : 'continue and fix the failure') + '"' });
    }
    return out;
  }

  const CSS = '.ktr-bar{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;margin-bottom:8px;font-size:13px;color:#b9acc7}'
    + '.ktr-note{margin:0 0 8px;font-size:12px;color:#b9acc7}.ktr-copied{min-height:1.2em;font-size:12px;color:#ffd58a;overflow-wrap:anywhere}'
    + '.ktr-group{margin:0 0 12px}.ktr-group h3{margin:0 0 4px;font-size:14px;color:#ffd58a;display:flex;gap:8px;align-items:baseline}'
    + '.ktr-group h3 .n{font-weight:bold}.ktr-group.sel{outline:2px solid #ffd58a;outline-offset:3px}'
    + '.ktr-hint{margin:0 0 6px;font-size:12px;color:#b9acc7}.ktr-empty{font-size:12px;color:#9d8fb0}'
    + '.ktr-list{list-style:none;margin:0;padding:0;display:grid;gap:6px}'
    + '.ktr-job{border:1px solid #3d3247;border-radius:3px;padding:6px 8px;display:grid;gap:4px}'
    + '.ktr-job .top{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px}.ktr-job .sum{font-size:13px;overflow-wrap:anywhere}'
    + '.ktr-job .err{font-size:12px;color:#e8a0a0;overflow-wrap:anywhere}.ktr-job .cmds{display:flex;gap:6px;flex-wrap:wrap}'
    + '.ktr-job code{font-size:12px;color:#9d8fb0;overflow-wrap:anywhere}';

  let drawer = null;
  krOffice.register({
    name: 'triage',
    group,
    commands,
    guardMessages,
    init(api) {
      const th = api.theme, B = api.boards;
      if (!B) return;
      let on = false, ver = -2, model = null, note = null;
      const regs = [];
      api.css(CSS);
      if (api.demo.active && api.flag('triage') === 'demo') api.demo.want('triage');   // init runs before the first poll: more exit codes

      const total = m => GROUPS.reduce((n, g) => n + m[g.key].length, 0);
      function refresh() { model = group(api.jobs(), j => B.matches(j)); }
      const cellRect = i => {
        const cw = (BOARD.w - 4) / COLS, ch = (BOARD.h - HEAD - 2) / 2, c = i % COLS, r = Math.floor(i / COLS), x0 = Math.round(BOARD.x + 2 + c * cw);
        return { x: x0, w: Math.round(BOARD.x + 2 + (c + 1) * cw) - x0, y: Math.round(BOARD.y + HEAD + r * ch), h: Math.round(ch) };
      };
      function labels() {
        if (!model) return;
        GROUPS.forEach((g, i) => {
          const r = regs[i]; if (!r) return;
          const n = model[g.key].length;
          r.update({ label: 'Failure triage, ' + g.title + ' (exit ' + (g.code === null ? 'other' : g.code) + '): ' + n + ' failed job' + (n === 1 ? '' : 's') + (B.active() ? ' (filtered)' : '') + '. Press Enter to expand.' });
        });
      }

      /* ---- copy ---- */
      function copyText(text) {
        const ok = () => { if (note) note.textContent = 'copied: ' + text + ' (paste it in your terminal)'; };
        const fail = () => { if (note) note.textContent = 'could not copy: select the command yourself: ' + text; };
        const fallback = () => {
          const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select();
          let done = false; try { done = document.execCommand('copy'); } catch (err) { done = false; }
          document.body.removeChild(ta); (done ? ok : fail)();
        };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, fallback); else fallback();
      }

      /* ---- the dialog ---- */
      function expand(focusKey) {
        if (api.panel.isOpen()) api.panel.close();
        const m = group(api.jobs(), j => B.matches(j)), all = api.jobs().length;
        api.camera.zoomTo({ x: BOARD.x - 90, y: BOARD.y - 40, w: BOARD.w + 180, h: 100 }, 450);
        api.panel.open({
          title: 'Failure triage',
          onClose() { note = null; api.camera.reset(); },
          build(body) {
            const el = api.el, f = B.filters(), names = Object.keys(f).filter(k => f[k]).map(k => k + ' = ' + clip(f[k], 40));
            const bar = [];
            if (names.length) {
              bar.push(el('span', { text: 'Filters kept: ' + names.join(', ') + ' (' + total(m) + ' failed of ' + all + ' jobs shown)' }));
              bar.push(el('button', { type: 'button', text: 'clear filters', on: { click() { B.clear(); expand(focusKey); } } }));
            } else bar.push(el('span', { text: 'No filters: ' + total(m) + ' failed of ' + all + ' jobs loaded' }));
            body.appendChild(el('div', { className: 'ktr-bar' }, bar));
            body.appendChild(el('p', { className: 'ktr-note', text: 'Read-only: the buttons only copy a command. Run it in your terminal.' }));
            note = el('div', { className: 'ktr-copied', role: 'status', 'aria-live': 'polite', text: '' });
            body.appendChild(note);
            let focusEl = null;
            GROUPS.forEach(g => {
              const list = m[g.key];
              const sec = el('section', { className: 'ktr-group' + (g.key === focusKey ? ' sel' : ''), 'aria-label': g.title }, [
                el('h3', {}, [el('span', { text: g.title }), el('span', { className: 'n', text: String(list.length) }), el('span', { className: 'ktr-empty', text: g.code === null ? 'exit: any other code' : 'exit ' + g.code })]),
              ]);
              if (g.key === focusKey) focusEl = sec;
              if (!list.length) { sec.appendChild(el('div', { className: 'ktr-empty', text: B.active() ? 'no match: clear the filters' : 'none' })); body.appendChild(sec); return; }
              sec.appendChild(el('p', { className: 'ktr-hint', text: g.hint }));
              if (g.key === 'guard') {   // the distinct guard messages, so none is lost
                const msgs = guardMessages(list);
                if (msgs.length) sec.appendChild(el('ul', { className: 'ktr-list' }, msgs.map(e => el('li', {}, [el('div', { className: 'ktr-job' }, [
                  el('div', { className: 'sum', text: e.msg }),
                  el('div', { className: 'err', text: 'blocked ' + e.count + (e.count === 1 ? ' time' : ' times') + ' in ' + e.jobs + (e.jobs === 1 ? ' job' : ' jobs') + (e.hint ? '. Hint: ' + e.hint : '') })])]))));
              }
              const ul = el('ul', { className: 'ktr-list' });
              list.forEach(j => {
                const sid = /^[0-9a-f]{4}$/.test(j.short) ? j.short : String(j.id);
                const kids = [el('div', { className: 'top' }, [
                  el('button', { type: 'button', text: sid, title: 'Open the job panel', on: { click() { if (api.panel.isOpen()) api.panel.close(); api.openJob(j.id); } } }),
                  el('span', { text: (j.role || 'dev') + (j.repo ? ' | ' + clip(j.repo, 40) : '') + ' | exit ' + (j.exit_code === null || j.exit_code === undefined ? '?' : j.exit_code) }),
                ]), el('div', { className: 'sum', text: clip(j.summary, 140) })];
                if (j.error_line) kids.push(el('div', { className: 'err', text: clip(j.error_line, 160) }));
                const cmds = commands(j, g.key);
                if (cmds.length) {
                  kids.push(el('div', { className: 'cmds' }, cmds.map(c => el('button', { type: 'button', text: 'copy ' + c.label, title: c.text, 'aria-label': 'Copy the command: ' + c.text, on: { click() { copyText(c.text); } } }))));
                  kids.push(el('code', { text: cmds[cmds.length - 1].text }));
                } else kids.push(el('div', { className: 'ktr-empty', text: 'no command: the job id has an unexpected form' }));
                ul.appendChild(el('li', {}, [el('div', { className: 'ktr-job' }, kids)]));
              });
              sec.appendChild(ul); body.appendChild(sec);
            });
            if (focusEl && focusEl.scrollIntoView) { try { focusEl.scrollIntoView({ block: 'nearest' }); } catch (err) { /* old browser */ } }
          },
        });
      }

      /* ---- on / off ---- */
      function apply() {
        const want = api.prefs.get(PREF, true) !== false;
        if (want === on) return;
        on = want; ver = -2;
        if (on) {
          GROUPS.forEach((g, i) => {
            const c = cellRect(i);
            regs[i] = api.regions.add({ id: 'triage-' + g.key, x: c.x, y: c.y, w: c.w, h: c.h, label: 'Failure triage: ' + g.title, cursor: 'pointer', onClick() { expand(g.key); } });
          });
        } else {
          GROUPS.forEach((g, i) => { api.regions.remove('triage-' + g.key); regs[i] = null; });
          if (api.panel.isOpen()) api.panel.close();
        }
      }
      apply();
      api.on('pref', e => { if (e.key === PREF) apply(); });

      drawer = function (ctx, t, a) {
        if (!on) return;
        const v = B.version();
        if (v !== ver || !model) { refresh(); ver = v; labels(); }
        const b = BOARD, n = total(model);
        a.rect(b.x, b.y + 2, b.w, b.h, th.shadow);
        a.rect(b.x, b.y, b.w, b.h, th.floorDark);
        a.rect(b.x + 1, b.y + 1, b.w - 2, b.h - 2, th.paper);
        a.rect(b.x + 1, b.y + 1, b.w - 2, 7, th.shadow);
        a.text('TRIAGE', b.x + 4, b.y + 4.5, th.paperInk, 4.5, 'left');
        a.text(String(n), b.x + b.w - 4, b.y + 4.5, n ? th.bad : th.paperInk, 5, 'right');
        GROUPS.forEach((g, i) => {
          const c = cellRect(i), k = model[g.key].length, mid = c.x + c.w / 2;
          a.rect(c.x + 1, c.y + 1, c.w - 2, 1.5, k ? th[g.tone] : th.stale);
          a.text(String(k), mid, c.y + 5.5, k ? th.paperInk : th.stale, 5.5, 'center');
          a.text(g.tag, mid, c.y + 10, th.paperInk, 3, 'center');
        });
      };
    },
    drawBehind(ctx, t, api) { if (drawer) drawer(ctx, t, api); },
  });
})();
