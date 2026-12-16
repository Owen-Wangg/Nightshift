// kr-order: 220
'use strict';
// kr office module "helpdesk": one status chip in the page header with ns doctor style health. It shows ALL OK, or the
// worst problem, named in words ("session billed, no jobs running"), not as a command. One click opens the dialog with every
// check, its detail and the command that fixes it (this replaces the idle-session bar and the session-health bar of the page).
//   - The checks come from /api/health (cheap, cached 60 s by the server, no new AWS call): the AWS login, a session
//     that still runs (it costs money), the age of the last job data, and the kr version.
//   - Click the chip for a panel with each check, its status and the command that fixes it.
//     The panel only copies a command to the clipboard; the office never runs anything.
// The page asks again every 60 s while it is visible (on the page's own poll). Every text on the page comes from this file or from a fixed
// sentence of the server and is put in the page with textContent only.
(function () {
  const NAME = 'helpdesk', POLL_MS = 60000, STALE_MS = 30000;
  // A command is only ever copied when it looks exactly like one of these.
  const SAFE_CMD = /^(?:aws sso login --profile [A-Za-z0-9_.-]{1,64}|aws login|(?:ns|night|kr) (?:stop|upgrade|doctor))$/;
  const WORDS = { aws: 'AWS login needed', session: 'session still running', jobs: 'job data is old' };   // when the server sends no `problem`
  const RANK = { ok: 0, warn: 1, bad: 2 };

  function cleanChecks(data) {   // only known fields, short strings; anything else is dropped
    if (!data || !Array.isArray(data.checks)) return null;
    const out = [];
    data.checks.slice(0, 12).forEach(c => {
      if (!c || typeof c !== 'object') return;
      const status = c.status in RANK ? c.status : 'warn';
      out.push({ id: String(c.id || '').slice(0, 20), label: String(c.label || c.id || '?').slice(0, 40), status,
        problem: String(c.problem || '').slice(0, 50), detail: String(c.detail || '').slice(0, 200), fix: typeof c.fix === 'string' && SAFE_CMD.test(c.fix) ? c.fix : null });
    });
    return out;
  }
  // The worst check decides: { status: ok|warn|bad|unknown, word } (the word is on the sign).
  function summarize(checks) {
    if (!checks) return { status: 'unknown', word: '?' };
    let worst = null;
    checks.forEach(c => { if (c.status !== 'ok' && (!worst || RANK[c.status] > RANK[worst.status])) worst = c; });
    return worst ? { status: worst.status, word: worst.problem || WORDS[worst.id] || 'check needed', fix: worst.fix || worst.detail || worst.label } : { status: 'ok', word: 'ALL OK', fix: '' };
  }

  krOffice.register({
    name: NAME,
    summarize, cleanChecks, safeCommand: c => SAFE_CMD.test(String(c)),
    init(api) {
      const th = api.theme;
      let checks = null, fetchedAt = 0, reportAt = 0, failed = false, busy = false;
      const metaEl = document.querySelector('meta[name="kr-token"]');
      const token = metaEl && metaEl.content && !metaEl.content.startsWith('__KR_') ? metaEl.content : '';

      function load() {
        if (busy) return Promise.resolve();
        busy = true;
        const p = api.demo.active && window.krDemo
          ? window.krDemo.api('/api/health' + (api.flag('health') ? '?mode=' + encodeURIComponent(api.flag('health')) : ''))
          : fetch('/api/health', { headers: { 'X-Kr-Token': token }, cache: 'no-store', signal: AbortSignal.timeout(20000) })
            .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
        return p.then(d => { const c = cleanChecks(d); checks = c; reportAt = (d && Number(d.generated_at) > 0 ? Number(d.generated_at) * 1000 : Date.now()); failed = !c; fetchedAt = Date.now(); },
          () => { failed = true; fetchedAt = Date.now(); }).then(() => { busy = false; refresh(); }, () => { busy = false; });
      }
      api.on('tick', () => { if (!document.hidden && Date.now() - fetchedAt >= POLL_MS) load(); else refresh(); });   // dies with the module
      load();

      // The server caches the report for 60 s: a job that started after it was made ends the "no jobs running" warning at once.
      const startedAfterReport = j => j.state === 'running' && Date.parse(j.started_at) > reportAt;
      function current() {
        if (!checks || !api.jobs().some(startedAfterReport)) return checks;
        return checks.map(c => (c.id === 'session' && c.status !== 'ok' && /no job running/.test(c.detail)
          ? Object.assign({}, c, { status: 'ok', detail: 'A session is running and is in use.', fix: null }) : c));
      }
      const mainEl = document.querySelector('main');
      const offline = () => !!mainEl && mainEl.classList.contains('stale');   // the page cannot reach the API: the checks are not current either
      function state() { return offline() ? { status: 'bad', word: 'OFFLINE' } : failed ? { status: 'unknown', word: '?' } : summarize(current()); }
      function labelText() {
        const s = state();
        if (offline()) return 'Health: the office cannot reach the API, so the checks are not current.';
        if (s.status === 'unknown') return 'Health: not known yet. Click for the checks.';
        if (s.status === 'ok') return 'Health: everything is fine. Click for the checks.';
        const bad = (current() || []).filter(c => c.status !== 'ok').map(c => c.label);
        return 'Health: a problem with ' + bad.join(', ') + '. Click for the fix.';
      }
      const chip = api.el('button', { id: 'kroHealth', type: 'button', 'aria-haspopup': 'dialog', on: { click: () => openPanel() } });
      const hdr = document.querySelector('header'), help = document.getElementById('bHelp');
      if (hdr) hdr.insertBefore(chip, help && help.parentNode === hdr ? help : null);
      function refresh() {
        const s = state();
        chip.textContent = s.status === 'unknown' ? 'health: ?' : s.word;   // ALL OK, or the problem in words
        chip.setAttribute('aria-label', labelText());
        chip.title = labelText();
        chip.setAttribute('data-status', s.status);
        chip.style.borderColor = s.status === 'ok' ? th.good : s.status === 'bad' ? th.bad : s.status === 'warn' ? th.warn : th.stale;
      }
      refresh();
      if (mainEl && window.MutationObserver) new MutationObserver(refresh).observe(mainEl, { attributes: true, attributeFilter: ['class'] });

      function copyText(text, note) {
        if (!SAFE_CMD.test(text)) return;
        const done = () => { note.textContent = 'copied: ' + text; };
        const fallback = () => {
          const ta = document.createElement('textarea');
          ta.value = text; ta.setAttribute('readonly', ''); ta.className = 'kr-hd-ghost';
          document.body.appendChild(ta); ta.select();
          let ok = false;
          try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
          document.body.removeChild(ta);
          note.textContent = ok ? 'copied: ' + text : 'copy failed: select the command and copy it yourself';
        };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback); else fallback();
      }

      api.css('.kr-hd-ghost{position:fixed;left:-9999px;top:0;opacity:0}'
        + '.kr-hd-row{border:1px solid ' + th.panelEdge + ';border-radius:6px;padding:8px 10px;margin:0 0 8px;display:grid;gap:4px}'
        + '.kr-hd-head{display:flex;gap:8px;align-items:center;font-weight:700}'
        + '.kr-hd-badge{font-size:11px;padding:1px 6px;border-radius:8px;color:' + th.paperInk + '}'
        + '.kr-hd-ok{background:' + th.good + '}.kr-hd-warn{background:' + th.warn + '}.kr-hd-bad{background:' + th.bad + ';color:' + th.paper + '}'
        + '.kr-hd-cmd{display:flex;gap:8px;align-items:center;flex-wrap:wrap}'
        + '.kr-hd-cmd code{background:' + th.signPlate + ';padding:2px 6px;border-radius:4px}'
        + '.kr-hd-note{color:' + th.muted + ';font-size:12px;margin:4px 0 0}');

      function openPanel() {
        if (Date.now() - fetchedAt > STALE_MS) load();
        api.panel.open({
          title: 'Help desk',
          build(el) {
            const s = state();
            el.appendChild(api.el('p', { text: s.status === 'ok' ? 'All checks pass.' : s.status === 'unknown'
              ? 'The health checks could not be read from the office server.' : 'Something needs a look. Fix it in your terminal.' }));
            (current() || []).forEach(c => {
              const row = api.el('div', { className: 'kr-hd-row' });
              row.appendChild(api.el('div', { className: 'kr-hd-head' }, [
                api.el('span', { text: c.label }),
                api.el('span', { className: 'kr-hd-badge kr-hd-' + c.status, text: c.status === 'ok' ? 'OK' : (c.status === 'bad' ? 'PROBLEM' : 'WARNING') }),
              ]));
              row.appendChild(api.el('div', { text: c.detail }));
              if (c.fix) {
                const note = api.el('span', { className: 'kr-hd-note', text: '' });
                const btn = api.el('button', { text: 'copy', 'aria-label': 'Copy the command ' + c.fix, on: { click: () => copyText(c.fix, note) } });
                row.appendChild(api.el('div', { className: 'kr-hd-cmd' }, [api.el('code', { text: c.fix }), btn, note]));
              }
              el.appendChild(row);
            });
            el.appendChild(api.el('p', { className: 'kr-hd-note', text: 'The office is read-only: the buttons only copy a command. Checks are cached for 60 seconds'
              + (fetchedAt ? '; last read ' + Math.max(0, Math.round((Date.now() - fetchedAt) / 1000)) + ' s ago.' : '.') }));
          },
        });
      }

      api.on('session:up', () => { fetchedAt = 0; });
      api.on('session:down', () => { fetchedAt = 0; });
    },
  });
})();
