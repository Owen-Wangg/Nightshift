// kr-order: 140
'use strict';
// kr office module "hover": a small card for a character. Hovering a character with the mouse, or moving keyboard focus to its
// hidden button, shows the job id, role, the first line of the task, the state, the run time and the last tool call. The card
// uses only what the page already polled (no request per hover; "last_tool" is a small field of /api/jobs). It stays inside the
// window, hides when the pointer leaves, focus leaves or Escape is pressed, and never takes the pointer (pointer-events: none),
// so clicks reach the canvas. Job text is untrusted: it reaches the page through api.el (textContent) only.
(function () {
  const NAME = 'hover', TASK_CHARS = 110, TOOL_CHARS = 80;
  const clip = (s, n) => { s = String(s == null ? '' : s).replace(/[\u0000-\u001f\u007f]+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };
  const firstLine = s => String(s == null ? '' : s).split(/\r?\n/).find(l => l.trim()) || '';

  function duration(sec) {
    if (typeof sec !== 'number' || !isFinite(sec) || sec < 0) return '';
    sec = Math.floor(sec);
    if (sec < 60) return sec + 's';
    const m = Math.floor(sec / 60);
    if (m < 60) return m + 'm ' + (sec % 60) + 's';
    return Math.floor(m / 60) + 'h ' + (m % 60) + 'm';
  }
  // the rows of a card: a pure function of the job, so it can be tested alone. `extra` is the seconds since the poll that carried it
  function rows(job, extra) {
    if (!job) return null;
    const live = job.state === 'running' && !job.elapsed_approx && typeof job.elapsed === 'number' ? job.elapsed + Math.max(0, extra || 0) : job.elapsed;
    let state = String(job.state || '?');
    if (job.state === 'finished' && typeof job.exit_code === 'number') state += job.exit_code === 0 ? ' (ok)' : ' (exit ' + job.exit_code + ')';
    else if (job.state === 'running' && job.activity) state += ' (' + job.activity + ')';
    const time = duration(live);
    return {
      title: clip(job.short || String(job.id || '').slice(-4), 12) + ' \u00b7 ' + clip(job.role || '?', 12),
      list: [
        ['Task', clip(firstLine(job.summary || job.prompt), TASK_CHARS) || '(no text)'],
        ['State', clip(state, 40)],
        ['Run time', time ? (job.elapsed_approx ? '~' : '') + time : '-'],
        ['Last tool', clip(job.last_tool, TOOL_CHARS) || '-'],
      ],
    };
  }
  // the character under a logical point (the same box the office uses for clicks); the lowest one wins
  function pick(chars, p) {
    let best = null;
    (chars || []).forEach(c => {
      if (c.box) { if (p.x >= c.box.x && p.x <= c.box.x + c.box.w && p.y >= c.box.y - 1 && p.y <= c.box.y + c.box.h + 1) best = c; return; }   // a box on the DONE shelf
      if (p.x >= c.x - 10 && p.x <= c.x + 10 && p.y >= c.y - 28 && p.y <= c.y + 22 && (!best || c.y > best.y)) best = c;
    });
    return best;
  }
  // where the card goes: right and below the anchor, flipped or clamped so that it stays in the viewport
  function place(ax, ay, cw, ch, vw, vh) {
    const gap = 14;
    let x = ax + gap, y = ay + gap;
    if (x + cw > vw - 4) x = ax - gap - cw;
    if (y + ch > vh - 4) y = ay - gap - ch;
    return { x: Math.max(4, Math.min(x, vw - cw - 4)), y: Math.max(4, Math.min(y, vh - ch - 4)) };
  }

  let card = null, shownFor = null, dismissed = null, kbId = null, mouse = null, api = null, bar = null;
  const seen = new Map();   // job id -> ms of the poll that delivered it (the clock of a running job ticks from there)

  function hide() {
    shownFor = null;
    if (card) card.hidden = true;
  }
  function show(id, ax, ay) {
    const job = api.job(id), r = rows(job, (api.now() - (seen.get(id) || api.now())) / 1000);
    if (!r) { hide(); return; }
    if (shownFor !== id || card.dataset.key !== JSON.stringify(r)) {   // rebuild only when the text changed
      while (card.firstChild) card.removeChild(card.firstChild);
      card.appendChild(api.el('div', { className: 'krh-title', text: r.title }));
      r.list.forEach(([k, v]) => card.appendChild(api.el('div', { className: 'krh-row' }, [api.el('span', { className: 'krh-k', text: k }), api.el('span', { className: 'krh-v', text: v })])));
      card.dataset.key = JSON.stringify(r);
    }
    shownFor = id;
    card.hidden = false;
    const b = card.getBoundingClientRect(), at = place(ax, ay, b.width, b.height, document.documentElement.clientWidth, document.documentElement.clientHeight);
    card.style.left = at.x + 'px'; card.style.top = at.y + 'px';
  }
  // client coordinates of a character, from its logical position
  function clientOf(c) {
    const cv = document.getElementById('cv'), b = cv.getBoundingClientRect();
    return { x: b.left + c.x / api.world.w * b.width, y: b.top + c.y / api.world.h * b.height };
  }
  function charById(id) { return api.characters().find(c => c.id === id) || null; }

  function onMove(ev) {
    const cv = document.getElementById('cv'), b = cv.getBoundingClientRect();
    mouse = { cx: ev.clientX, cy: ev.clientY };
    const c = pick(api.characters(), { x: (ev.clientX - b.left) / b.width * api.world.w, y: (ev.clientY - b.top) / b.height * api.world.h });
    if (!c) { dismissed = null; if (kbId === null) hide(); return; }
    cv.title = '';   // the card replaces the browser's own tooltip
    if (c.id === dismissed) return;
    dismissed = null;
    show(c.id, ev.clientX, ev.clientY);
  }
  function onLeave() { mouse = null; dismissed = null; if (kbId === null) hide(); }

  function syncButtons() {
    if (!bar) return;
    const ids = api.characters().map(c => c.id), have = new Map();
    Array.from(bar.children).forEach(b => { if (ids.includes(b.dataset.job)) have.set(b.dataset.job, b); else bar.removeChild(b); });
    ids.forEach(id => {
      const j = api.job(id); if (!j) return;
      const label = 'Job ' + (j.short || id) + ', ' + (j.role || '?') + ', ' + (j.state || '?') + '. Enter opens the job.';
      let b = have.get(id);
      if (!b) {
        b = api.el('button', { type: 'button', 'data-job': id, 'aria-label': label, on: {
          focus() { kbId = id; dismissed = null; const c = charById(id); if (c) { const p = clientOf(c); show(id, p.x, p.y); } },
          blur() { if (kbId === id) { kbId = null; hide(); } },
          click() { api.openJob(id); },
        } });
        bar.appendChild(b);
      } else if (b.getAttribute('aria-label') !== label) b.setAttribute('aria-label', label);
    });
  }
  function onKey(ev) {
    if (ev.key !== 'Escape' || !card || card.hidden) return;
    dismissed = shownFor; hide();   // the key is not consumed: other Escape handlers (panel, zoom) still run
  }

  krOffice.register({
    name: NAME,
    rows, pick, place, duration,
    init(a) {
      api = a;
      api.css('.krh-card{position:fixed;z-index:60;max-width:min(300px,calc(100vw - 8px));box-sizing:border-box;padding:6px 8px;pointer-events:none;'
        + 'background:' + api.theme.signPlate + ';color:' + api.theme.signInk + ';border:2px solid ' + api.theme.accent + ';border-radius:3px;font:12px/1.35 monospace;'
        + 'box-shadow:2px 2px 0 rgba(0,0,0,.35)}.krh-card[hidden]{display:none}.krh-title{font-weight:bold;margin-bottom:3px}'
        + '.krh-row{display:flex;gap:6px}.krh-k{flex:0 0 66px;opacity:.7}.krh-v{flex:1 1 auto;min-width:0;overflow-wrap:anywhere}');
      card = api.el('div', { className: 'krh-card', role: 'tooltip', id: 'krh-card', hidden: 'hidden', 'aria-hidden': 'true' });
      document.body.appendChild(card);
      bar = api.el('div', { className: 'sr', role: 'group', 'aria-label': 'Characters: focus one to see its card' });
      const stage = document.getElementById('stage') || document.body;
      stage.appendChild(bar);
      const cv = document.getElementById('cv');
      cv.addEventListener('mousemove', onMove); cv.addEventListener('mouseleave', onLeave);
      document.addEventListener('keydown', onKey);
      api.on('tick', e => {
        const t = api.now();
        (e.jobs || []).forEach(j => { const old = seen.get(j.id); if (old === undefined || e.changed) seen.set(j.id, t); });
        seen.forEach((_, id) => { if (!(e.jobs || []).some(j => j.id === id)) seen.delete(id); });
        syncButtons();
        if (shownFor && !(card.hidden)) {   // keep the card current while it is open
          if (kbId) { const c = charById(kbId); if (c) { const p = clientOf(c); show(kbId, p.x, p.y); } else hide(); }
          else if (mouse) show(shownFor, mouse.cx, mouse.cy);
        }
      });
      syncButtons();
    },
    drawFront(ctx, t, a) {
      if (!kbId) return;
      const c = charById(kbId); if (!c) return;
      ctx.strokeStyle = a.theme.accent; ctx.lineWidth = 1; ctx.setLineDash([3, 2]);
      ctx.strokeRect(Math.round(c.x) - 10.5, Math.round(c.y) - 28.5, 21, 50); ctx.setLineDash([]);
    },
  });
})();
