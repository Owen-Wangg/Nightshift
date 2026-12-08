// kr-order: 150
'use strict';
// kr office module "bubble": the latest log line of a running job as a small speech bubble beside the seated
// character's head, in the free strip between two desks. The text is the `last_line` field the job list already
// carries (one poll for every job, cached 5 s by the server), so the module makes no request of its own. It keeps
// a clipped, cleaned copy per job, shows at most 3 bubbles at once and rotates through the running jobs every 7 s.
// Only desks of the dev, hot, research and ops pools qualify: elsewhere there is no free space beside the head.
// Text is drawn on the canvas only. `#still=1` shows the first three without rotating; reduced motion does not fade.
// Pref `bubble` (default on) switches it off.
(function () {
  const NAME = 'bubble', PREF = 'bubble';
  const POOLS = ['dev', 'hot', 'research', 'ops'];
  const MAX_SHOWN = 3, ROTATE_MS = 7000, FADE_MS = 300, FONT = 5, MIN_W = 34, MAX_CHARS = 120;
  const HEAD_DX = 15, BUB_H = 11, BUB_DY = -26;   // from the desk x and y: the bubble sits at y-26 .. y-15, right of the head

  // a log line as short plain text: control characters out, spaces collapsed, "[tool] X" shown as "> X"
  function clean(line) {
    let s = String(line === null || line === undefined ? '' : line).slice(0, 400);
    s = s.replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069]/g, ' ').replace(/\s+/g, ' ').trim();
    s = s.replace(/^\[tool\]\s*/i, '> ').replace(/^kr-guard BLOCKED:\s*/i, 'blocked: ');
    return s.length > MAX_CHARS ? s.slice(0, MAX_CHARS) : s;
  }
  // the text cut to `max` characters, with an ellipsis (three dots) when it was cut
  function clip(text, max) {
    if (max < 6) return '';
    return text.length <= max ? text : text.slice(0, max - 3).trimEnd() + '...';
  }
  // the horizontal room next to each desk: { side: 1 right | -1 left, x, w } or null; desks sorted by pool, y, x
  function layout(desks, charW) {
    const out = [];
    desks.forEach(d => {
      if (POOLS.indexOf(d.pool) < 0) return;
      const row = desks.filter(o => o.pool === d.pool && o.y === d.y && o !== d);
      const right = row.filter(o => o.x > d.x).sort((a, b) => a.x - b.x)[0];
      const left = row.filter(o => o.x < d.x).sort((a, b) => b.x - a.x)[0];
      const rightEdge = right ? right.x - right.w / 2 - 3 : 796, leftEdge = left ? left.x + left.w / 2 + 3 : 4;
      const rw = rightEdge - (d.x + HEAD_DX), lw = (d.x - HEAD_DX) - leftEdge;
      const side = rw >= MIN_W || rw >= lw ? 1 : -1, room = side === 1 ? rw : lw;
      if (room < MIN_W) return;
      out.push({ desk: d, side, room: Math.floor(room), chars: Math.floor((room - 6) / charW) });
    });
    return out;
  }
  // which of n candidates show at the time `now`: all when there are few, else a window of 3 that moves every ROTATE_MS
  function window3(n, now, still) {
    const idx = [];
    if (n <= MAX_SHOWN) { for (let i = 0; i < n; i++) idx.push(i); return idx; }
    const start = still ? 0 : (Math.floor(now / ROTATE_MS) * MAX_SHOWN) % n;
    for (let i = 0; i < MAX_SHOWN; i++) idx.push((start + i) % n);
    return idx;
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { clean, clip, layout, window3 };

  const charW = FONT * 0.62;   // a monospace glyph is 0.6 em wide; a measured width depends on which font loaded

  let lines = new Map();   // job id -> cleaned text of the running job
  let placed = [];         // layout of the desks, rebuilt when the desks or the lines change
  let placedKey = '';
  let shown = [];          // [{ job, text, w, side, x, y, since }] what is drawn right now
  let shownKey = '', shownAt = 0;
  let pick = () => [];

  krOffice.register({
    name: NAME,
    init(api) {
      const still = api.flag('still') === '1';
      function readJobs() {
        const next = new Map();
        api.jobs().forEach(j => {
          if (!j || j.state !== 'running') return;
          const t = clean(j.last_line);
          if (t) next.set(j.id, t);
        });
        lines = next;
      }
      readJobs();
      api.on('tick', readJobs);
      pick = () => {
        const desks = api.desks();
        const key = desks.map(d => d.pool + d.x + ',' + d.y + (d.job || '')).join(';');
        if (key !== placedKey) { placedKey = key; placed = layout(desks, charW); }
        const cand = placed.filter(p => p.desk.job && lines.has(p.desk.job));
        return window3(cand.length, api.now(), still).map(i => cand[i]);
      };
    },
    drawFront(ctx, t, api) {
      if (api.prefs.get(PREF, true) === false || (typeof document !== 'undefined' && document.hidden)) return;
      const picks = pick();
      const key = picks.map(p => p.desk.job).join('|');
      const now = api.now();
      if (key !== shownKey) { shownKey = key; shownAt = now; }
      const fade = api.reduced() ? 1 : Math.min(1, (now - shownAt) / FADE_MS);
      shown = [];
      picks.forEach(p => {
        const text = clip(lines.get(p.desk.job), p.chars);
        if (!text) return;
        const w = Math.min(p.room, Math.ceil(text.length * charW) + 6);
        const d = p.desk, h = BUB_H;
        const x = p.side === 1 ? d.x + HEAD_DX : d.x - HEAD_DX - w, y = d.y + BUB_DY;
        shown.push({ job: d.job, text, x, y, w, h, side: p.side });
        ctx.globalAlpha = fade;
        api.rect(x + 1, y + 1, w, h, api.theme.shadow);
        api.rect(x, y, w, h, api.theme.paper);
        api.rect(x, y, w, 1, api.theme.ink); api.rect(x, y + h - 1, w, 1, api.theme.ink);
        api.rect(x, y, 1, h, api.theme.ink); api.rect(x + w - 1, y, 1, h, api.theme.ink);
        // the tail points at the head
        const tx = p.side === 1 ? x - 2 : x + w, ty = y + h - 4;
        api.rect(tx, ty, 2, 2, api.theme.paper); api.rect(p.side === 1 ? x - 1 : x + w - 1, ty - 1, 1, 4, api.theme.paper);
        api.text(text, x + 3, y + h / 2 + 0.3, api.theme.paperInk, FONT, 'left');
        ctx.globalAlpha = 1;
      });
    },
  });
})();
