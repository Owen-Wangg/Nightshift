// kr-order: 240
'use strict';
// kr office module "report": a one page summary of today's jobs as plain text and Markdown, with a copy button.
//
// The entry is a section ("Daily report") that the module adds to the Office extras panel of m-ambience.js: a small
// observer waits for that dialog, so neither m-ambience.js nor office.js is edited. The panel shows the text in a
// read-only text area and the buttons only copy it to the clipboard: nothing is sent and nothing is run.
// Job text is untrusted: it is cut to one line, stripped of control characters, @mentions are defused for chat tools,
// the Markdown form escapes its markup characters, and the page only ever shows it through textContent / .value.
// The cost line repeats the accountant's estimate (same rates and the "jobs share one session" merge, see
// m-accountant.js); it is an estimate from run times, not a bill.
(function () {
  const NAME = 'report';
  const RATES = { vcpuHour: 0.1276, gbHour: 0.0169, vcpu: 2, gb: 8, currency: 'USD' };   // as in m-accountant.js
  const MAX_ITEMS = 25, MAX_LINE = 110, MAX_REASON = 140, DAY = 86400;

  /* ---------------------------------------------------------------- pure helpers (also used by the tests) */
  function rates(over) {
    const r = Object.assign({}, RATES);
    if (over && typeof over === 'object') {
      ['vcpuHour', 'gbHour'].forEach(k => { if (typeof over[k] === 'number' && isFinite(over[k]) && over[k] >= 0) r[k] = over[k]; });
      ['vcpu', 'gb'].forEach(k => { if (typeof over[k] === 'number' && isFinite(over[k]) && over[k] > 0) r[k] = over[k]; });
      if (typeof over.currency === 'string' && /^[A-Za-z]{3}$/.test(over.currency)) r.currency = over.currency.toUpperCase();
    }
    return r;
  }
  const perSecond = r => (r.vcpu * r.vcpuHour + r.gb * r.gbHour) / 3600;
  function money(v, cur) {
    const sym = cur === 'USD' ? '$' : cur + ' ';
    if (!(v > 0)) return '~' + sym + '0.00';
    return '~' + sym + (v < 1 ? v.toFixed(3) : v < 100 ? v.toFixed(2) : String(Math.round(v)));
  }
  const pad = n => String(n).padStart(2, '0');
  const dayLabel = ms => { const d = new Date(ms); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); };
  const dayStart = ms => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; };

  // one line of untrusted text: no control characters, no bidi marks, @mentions defused, cut to max characters
  function clean(s, max) {
    let t = String(s == null ? '' : s).replace(/[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]+/g, ' ').replace(/\s+/g, ' ').trim();
    t = t.replace(/@(?=[A-Za-z0-9_!<])/g, '@\u200b');
    return t.length > max ? t.slice(0, max - 3) + '...' : t;
  }
  const md = s => s.replace(/[\\`*_{}\[\]<>#|~]/g, m => '\\' + m);   // Markdown: escape markup in untrusted text

  function spanOf(j) {
    const res = j && j.result, a = res && typeof res.began_at === 'number' ? res.began_at : null;
    const b = res && typeof res.ended_at === 'number' ? res.ended_at : null;
    if (a !== null && b !== null && b >= a) return { a, b: a + Math.min(b - a, 8 * 3600) };
    const s = Date.parse(j && j.started_at) / 1000;
    if (!isFinite(s) || typeof j.elapsed !== 'number' || !(j.elapsed >= 0)) return null;
    return { a: s, b: s + Math.min(j.elapsed, 8 * 3600) };
  }
  function merged(spans) {
    const out = [];
    spans.slice().sort((x, y) => x.a - y.a).forEach(x => {
      const last = out[out.length - 1];
      if (last && x.a <= last.b) { if (x.b > last.b) last.b = x.b; } else out.push({ a: x.a, b: x.b });
    });
    return out;
  }
  function reasonOf(j) {
    const res = j.result && j.result.reason;
    if (j.error_line) return clean(j.error_line, MAX_REASON);
    if (res) return clean(res, MAX_REASON);
    if (j.blocked_last) return 'blocked: ' + clean(j.blocked_last, MAX_REASON - 9);
    const c = j.exit_code;
    if (c === 143) return 'stopped (exit code 143)';
    if (c === 130) return 'interrupted (exit code 130)';
    return 'exit code ' + clean(c, 12);
  }
  function startMs(j) { const s = Date.parse(j && j.started_at); return isFinite(s) ? s : null; }

  // jobs: the page's job list; refMs: the day to report (milliseconds); over: window.krOfficeRates. Returns a new object.
  function build(jobs, refMs, over) {
    const d0 = dayStart(refMs), d1 = d0 + DAY, r = rates(over);
    const today = (jobs || []).filter(j => { const s = startMs(j); return j && s !== null && s / 1000 >= d0 && s / 1000 < d1; });
    const info = j => ({ short: clean(j.short || j.id, 12), role: clean(j.role, 12), repo: clean(j.repo || '', 40), summary: clean(j.summary, MAX_LINE) });
    const rep = { day: dayLabel(d0 * 1000), total: today.length, done: [], failed: [], running: [], blocked: [], stale: [], branches: [], batches: [], cost: 0, currency: r.currency };
    const batches = new Map(), branches = new Map(), spans = [];
    today.forEach(j => {
      const row = info(j);
      let kind;
      if (j.state === 'finished') { kind = j.exit_code === 0 ? 'done' : 'failed'; if (kind === 'failed') row.reason = reasonOf(j); }
      else if (j.state === 'stale') kind = 'stale';
      else kind = j.activity === 'blocked' ? 'blocked' : 'running';
      rep[kind].push(row);
      const sp = spanOf(j); if (sp) spans.push(sp);
      if (j.branch) {
        const name = clean(j.branch, 80), pr = j.links && j.links.pr ? /(\d+)$/.exec(String(j.links.pr)) : null;
        const old = branches.get(name);
        branches.set(name, { name, repo: row.repo, pr: pr ? pr[1] : (old && old.pr) || '' });
      }
      if (j.batch) {
        const name = clean(j.batch, 40), b = batches.get(name) || { name, jobs: 0, done: 0, failed: 0, open: 0 };
        b.jobs++;
        if (kind === 'done') b.done++; else if (kind === 'failed') b.failed++; else b.open++;
        batches.set(name, b);
      }
    });
    const lo = Math.max(d0, 0), hi = d1;
    rep.cost = merged(spans).reduce((n, x) => n + Math.max(0, Math.min(x.b, hi) - Math.max(x.a, lo)), 0) * perSecond(r);
    rep.branches = Array.from(branches.values()).sort((a, b) => a.name < b.name ? -1 : 1);
    rep.batches = Array.from(batches.values()).sort((a, b) => a.name < b.name ? -1 : 1);
    return rep;
  }

  function counts(rep) {
    const parts = [['done', rep.done], ['failed', rep.failed], ['running', rep.running], ['blocked', rep.blocked], ['stale', rep.stale]]
      .filter(p => p[1].length).map(p => p[1].length + ' ' + p[0]);
    return parts.length ? parts.join(', ') : 'none';
  }
  const who = x => x.short + ' (' + x.role + (x.repo ? ', ' + x.repo : '') + ')';
  const more = (list, n) => list.length > n ? ['... and ' + (list.length - n) + ' more'] : [];

  function toText(rep) {
    const L = ['kr daily report ' + rep.day, '', 'Jobs: ' + rep.total + ' (' + counts(rep) + ')',
      'Estimated cost: ' + money(rep.cost, rep.currency) + ' (estimate from run times, not a bill)', ''];
    const list = (title, items, fmt) => {
      L.push(title + ' (' + items.length + ')');
      if (!items.length) L.push('  none');
      items.slice(0, MAX_ITEMS).forEach(x => L.push('  - ' + fmt(x)));
      more(items, MAX_ITEMS).forEach(m => L.push('  ' + m));
      L.push('');
    };
    list('Done', rep.done, x => who(x) + ': ' + x.summary);
    list('Failed', rep.failed, x => who(x) + ': ' + x.summary + ' [' + x.reason + ']');
    if (rep.blocked.length) list('Blocked', rep.blocked, x => who(x) + ': ' + x.summary);
    if (rep.stale.length) list('Stale', rep.stale, x => who(x) + ': ' + x.summary);
    if (rep.running.length) list('Still running', rep.running, x => who(x) + ': ' + x.summary);
    list('Branches pushed', rep.branches, b => b.name + (b.repo ? ' (' + b.repo + ')' : '') + (b.pr ? ' PR #' + b.pr : ''));
    list('Flows and fans', rep.batches, b => b.name + ': ' + b.jobs + ' jobs, ' + b.done + ' done, ' + b.failed + ' failed, ' + b.open + ' open');
    return L.join('\n').replace(/\n+$/, '') + '\n';
  }

  function toMarkdown(rep) {
    const L = ['# kr daily report ' + rep.day, '', '**Jobs:** ' + rep.total + ' (' + counts(rep) + ')  ',
      '**Estimated cost:** ' + money(rep.cost, rep.currency) + ' _(estimate from run times, not a bill)_', ''];
    const list = (title, items, fmt) => {
      L.push('## ' + title + ' (' + items.length + ')', '');
      if (!items.length) L.push('_none_');
      items.slice(0, MAX_ITEMS).forEach(x => L.push('- ' + fmt(x)));
      more(items, MAX_ITEMS).forEach(m => L.push('- _' + m + '_'));
      L.push('');
    };
    const w = x => '`' + x.short.replace(/`/g, '') + '` ' + md(x.role) + (x.repo ? ' ' + md(x.repo) : '');
    list('Done', rep.done, x => w(x) + ': ' + md(x.summary));
    list('Failed', rep.failed, x => w(x) + ': ' + md(x.summary) + ' (' + md(x.reason) + ')');
    if (rep.blocked.length) list('Blocked', rep.blocked, x => w(x) + ': ' + md(x.summary));
    if (rep.stale.length) list('Stale', rep.stale, x => w(x) + ': ' + md(x.summary));
    if (rep.running.length) list('Still running', rep.running, x => w(x) + ': ' + md(x.summary));
    list('Branches pushed', rep.branches, b => '`' + b.name.replace(/`/g, '') + '`' + (b.repo ? ' ' + md(b.repo) : '') + (b.pr ? ' PR #' + b.pr : ''));
    list('Flows and fans', rep.batches, b => '`' + b.name.replace(/`/g, '') + '`: ' + b.jobs + ' jobs, ' + b.done + ' done, ' + b.failed + ' failed, ' + b.open + ' open');
    return L.join('\n').replace(/\n+$/, '') + '\n';
  }

  krOffice.register({
    name: NAME,
    testing: { build, toText, toMarkdown, clean, rates },
    init(api) {
      const T = api.theme;
      api.css('.kro-report { color: ' + T.ink + '; font-size: 12px; line-height: 1.4; }'
        + '.kro-report p { margin: 4px 0; color: ' + T.muted + '; }'
        + '.kro-report .row { display: flex; gap: 8px; flex-wrap: wrap; margin: 8px 0; align-items: center; }'
        + '.kro-report textarea { width: 100%; box-sizing: border-box; min-height: 260px; background: ' + T.panel + '; color: ' + T.ink
        + '; border: 1px solid ' + T.panelEdge + '; font: 12px/1.4 monospace; padding: 6px; resize: vertical; }'
        + '.kro-report .st { color: ' + T.good + '; min-height: 1.4em; }'
        + '.kro-report-entry { margin-top: 12px; }'
        + '.kro-report-entry h3 { margin: 12px 0 4px; font-size: 12px; }');

      let format = api.prefs.get('report-format', 'text') === 'markdown' ? 'markdown' : 'text';
      const current = () => build(api.jobs(), refMs(), window.krOfficeRates);
      // in the demo the jobs are dated in the past: report the day of the newest one
      function refMs() {
        if (!api.demo.active) return api.now();
        return api.jobs().reduce((m, j) => Math.max(m, startMs(j) || 0), 0) || api.now();
      }
      const render = () => format === 'markdown' ? toMarkdown(current()) : toText(current());

      function openReport() {
        api.panel.open({ title: 'Daily report (read only: copy it, nothing is sent)', build(body) {
          const area = api.el('textarea', { readonly: true, 'aria-label': 'Daily report' });
          const status = api.el('div', { className: 'st', role: 'status', 'aria-live': 'polite' });
          const show = () => { area.value = render(); };
          const tabs = ['text', 'markdown'].map(f => api.el('button', { type: 'button', 'data-format': f, 'aria-pressed': String(f === format),
            text: f === 'text' ? 'Plain text' : 'Markdown',
            on: { click: () => { format = f; api.prefs.set('report-format', f); tabs.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.format === f))); show(); status.textContent = ''; } } }));
          const copy = api.el('button', { type: 'button', id: 'kroReportCopy', text: 'Copy', on: { click: () => doCopy(area, status) } });
          body.appendChild(api.el('div', { className: 'kro-report' }, [
            api.el('p', { text: 'Today\'s jobs for Slack or email. The cost is an estimate from run times, not your AWS bill.' }),
            api.el('div', { className: 'row' }, tabs.concat([copy])), area, status]));
          show();
        } });
      }
      function doCopy(area, status) {
        const text = area.value;
        const fallback = () => {
          area.focus(); area.select();
          let ok = false;
          try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
          status.textContent = ok ? 'Copied.' : 'Copy is blocked here: the text is selected, press Ctrl+C.';
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(() => { status.textContent = 'Copied.'; }, fallback);
        } else fallback();
      }

      // the entry in the Office extras panel
      function addEntry(body) {
        if (!body || body.querySelector('.kro-report-entry')) return;
        const sec = api.el('section', { className: 'kro-report-entry' }, [
          api.el('h3', { text: 'Daily report' }),
          api.el('div', { className: 'kra-note', text: 'A one page summary of today\'s jobs as text or Markdown, to copy into Slack or email.' }),
          api.el('button', { type: 'button', id: 'kroReportOpen', className: 'kra-btn', text: 'Daily report', on: { click: openReport } })]);
        body.insertBefore(sec, body.firstChild);   // first, so it is visible without scrolling
      }
      function scan(node) {
        if (!node || node.nodeType !== 1) return;
        const dlg = node.matches('.kro-dialog') ? node : node.querySelector('.kro-dialog');
        if (!dlg) return;
        const title = dlg.querySelector('.kro-head strong');
        if (title && title.textContent === 'Office extras') addEntry(dlg.querySelector('.kro-body'));
      }
      new MutationObserver(list => list.forEach(m => m.addedNodes.forEach(scan))).observe(document.body, { childList: true });
    },
  });
})();
