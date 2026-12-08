// kr-order: 220
'use strict';
// kr office module "helpdesk": a help desk in the lobby (the rug at x 536..586) with a receptionist who shows kr doctor
// style health. Green when all is fine, otherwise a sign naming the problem (LOGIN, STOP, DATA, CHECK).
//   - The checks come from /api/health (cheap, cached 60 s by the server, no new AWS call): the AWS login, a session
//     that still runs (it costs money), the age of the last job data, and the kr version.
//   - Click the desk (or press Enter on it) for a panel with each check, its status and the command that fixes it.
//     The panel only copies a command to the clipboard; the office never runs anything.
// The page asks again every 60 s while it is visible (on the page's own poll). Every text on the page comes from this file or from a fixed
// sentence of the server and is drawn on the canvas or put in the panel with textContent only.
(function () {
  const NAME = 'helpdesk', POLL_MS = 60000, STALE_MS = 30000;
  const DESK = { x: 538, y: 330, w: 40, h: 48 };   // the whole help desk; the lobby rug is x 536..586, the plant stands at x 579
  // A command is only ever copied when it looks exactly like one of these.
  const SAFE_CMD = /^(?:aws sso login --profile [A-Za-z0-9_.-]{1,64}|aws login|kr stop|kr upgrade|kr doctor)$/;
  const WORDS = { aws: 'LOGIN', session: 'STOP', jobs: 'DATA' };
  const RANK = { ok: 0, warn: 1, bad: 2 };

  function cleanChecks(data) {   // only known fields, short strings; anything else is dropped
    if (!data || !Array.isArray(data.checks)) return null;
    const out = [];
    data.checks.slice(0, 12).forEach(c => {
      if (!c || typeof c !== 'object') return;
      const status = c.status in RANK ? c.status : 'warn';
      out.push({ id: String(c.id || '').slice(0, 20), label: String(c.label || c.id || '?').slice(0, 40), status,
        detail: String(c.detail || '').slice(0, 200), fix: typeof c.fix === 'string' && SAFE_CMD.test(c.fix) ? c.fix : null });
    });
    return out;
  }
  // The worst check decides: { status: ok|warn|bad|unknown, word } (the word is on the sign).
  function summarize(checks) {
    if (!checks) return { status: 'unknown', word: '?' };
    let worst = null;
    checks.forEach(c => { if (c.status !== 'ok' && (!worst || RANK[c.status] > RANK[worst.status])) worst = c; });
    return worst ? { status: worst.status, word: WORDS[worst.id] || 'CHECK' } : { status: 'ok', word: 'ALL OK' };
  }

  krOffice.register({
    name: NAME,
    summarize, cleanChecks, safeCommand: c => SAFE_CMD.test(String(c)),
    init(api) {
      const th = api.theme;
      let checks = null, fetchedAt = 0, failed = false, busy = false;
      const metaEl = document.querySelector('meta[name="kr-token"]');
      const token = metaEl && metaEl.content && !metaEl.content.startsWith('__KR_') ? metaEl.content : '';

      function load() {
        if (busy) return Promise.resolve();
        busy = true;
        const p = api.demo.active && window.krDemo
          ? window.krDemo.api('/api/health' + (api.flag('health') ? '?mode=' + encodeURIComponent(api.flag('health')) : ''))
          : fetch('/api/health', { headers: { 'X-Kr-Token': token }, cache: 'no-store', signal: AbortSignal.timeout(20000) })
            .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
        return p.then(d => { const c = cleanChecks(d); checks = c; failed = !c; fetchedAt = Date.now(); },
          () => { failed = true; fetchedAt = Date.now(); }).then(() => { busy = false; refresh(); }, () => { busy = false; });
      }
      api.on('tick', () => { if (!document.hidden && Date.now() - fetchedAt >= POLL_MS) load(); });   // dies with the module
      load();

      function state() { return failed ? { status: 'unknown', word: '?' } : summarize(checks); }
      function labelText() {
        const s = state();
        if (s.status === 'unknown') return 'Help desk: health not known yet. Click for the checks.';
        if (s.status === 'ok') return 'Help desk: everything is fine. Click for the checks.';
        const bad = (checks || []).filter(c => c.status !== 'ok').map(c => c.label);
        return 'Help desk: a problem with ' + bad.join(', ') + '. Click for the fix.';
      }
      const region = api.regions.add({ id: 'desk', x: DESK.x, y: DESK.y, w: DESK.w, h: DESK.h, cursor: 'pointer', label: labelText(), onClick: openPanel });
      function refresh() { region.update({ label: labelText() }); }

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
            (checks || []).forEach(c => {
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

      // ---- drawing: the receptionist, the desk, a monitor and a sign, all inside DESK
      api.scene.add({ y: DESK.y + DESK.h - 2, draw(ctx, t) {
        const s = state(), R = api.rect;
        const lamp = s.status === 'ok' ? th.good : (s.status === 'bad' ? th.bad : (s.status === 'warn' ? th.warn : th.stale));
        const blink = s.status !== 'ok' && s.status !== 'unknown' && !api.reduced() && api.flag('still') !== '1' && Math.floor(t * 2) % 2 === 0;
        const x = DESK.x, y = DESK.y;
        // the receptionist (behind the desk): hair, head, body
        R(x + 8, y + 5, 8, 3, th.signPlate); R(x + 8, y + 8, 8, 7, th.paper);
        R(x + 10, y + 11, 1, 1, th.signPlate); R(x + 13, y + 11, 1, 1, th.signPlate);
        R(x + 6, y + 15, 12, 12, s.status === 'ok' ? th.info : th.roles.ops);
        R(x + 6, y + 17, 12, 1, th.shadow);
        // headset
        R(x + 7, y + 8, 1, 4, th.metal); R(x + 8, y + 12, 3, 1, th.metal);
        // the monitor on the desk: a check mark when fine, a bar and a dot for a problem
        R(x + 24, y + 16, 14, 10, th.metal); R(x + 25, y + 17, 12, 8, th.signPlate);
        if (s.status === 'ok') { R(x + 27, y + 22, 2, 2, th.good); R(x + 29, y + 23, 2, 2, th.good); R(x + 31, y + 20, 2, 2, th.good); R(x + 33, y + 18, 2, 2, th.good); }
        else if (s.status === 'unknown') { R(x + 28, y + 20, 6, 1, th.stale); R(x + 28, y + 23, 3, 1, th.stale); }
        else { R(x + 30, y + 18, 2, 4, lamp); R(x + 30, y + 23, 2, 2, lamp); }
        R(x + 30, y + 26, 2, 2, th.metal);
        // the status lamp above the receptionist
        R(x + 18, y + 3, 6, 6, th.signPlate); R(x + 19, y + 4, 4, 4, blink ? th.shadow : lamp);
        // the desk and its sign
        R(x, y + 28, DESK.w, 18, th.floorDark); R(x, y + 28, DESK.w, 2, th.floor); R(x, y + 46, DESK.w, 2, th.shadow);
        R(x + 3, y + 32, DESK.w - 6, 11, th.signPlate); R(x + 3, y + 32, DESK.w - 6, 1, lamp);
        api.text(s.word, x + DESK.w / 2, y + 38, s.status === 'ok' ? th.good : (s.status === 'unknown' ? th.muted : lamp), 5, 'center');
      } });

      if (api.debug('rooms')) {
        api.scene.add({ y: 389, draw(ctx) { ctx.strokeStyle = th.accent; ctx.strokeRect(DESK.x + 0.5, DESK.y + 0.5, DESK.w - 1, DESK.h - 1); } });
      }
      api.on('session:up', () => { fetchedAt = 0; });
      api.on('session:down', () => { fetchedAt = 0; });
    },
  });
})();
