// kr-order: 150
'use strict';
// kr office module "bubble": the latest log line of a running job as a small speech bubble ABOVE the seated character's
// head, with its tail on the head. The text is the `last_line` field the job list already carries (one poll for every job,
// cached 5 s by the server), so the module makes no request of its own. It keeps a clipped, cleaned copy per job, shows at
// most 3 bubbles at once and rotates through the running jobs every 7 s.
// A bubble never covers a desk plate, a status icon, a sign or another desk's interns: the office lists those rectangles
// (api.labels()) and a desk whose strip above the head is taken (the plate of the desk in front of it) gets no bubble, or
// a narrower one, or one shifted sideways. A blocked or failed job (they stand at the guard or the help desk) gets none.
// Only desks of the dev, hot, research and ops pools qualify. Text is drawn on the canvas only. `#still=1` shows the first
// three without rotating; reduced motion does not fade. Pref `bubble` (default on) switches it off.
(function () {
  const NAME = 'bubble', PREF = 'bubble';
  const POOLS = ['dev', 'hot', 'research', 'ops'];
  const MAX_SHOWN = 3, ROTATE_MS = 7000, FADE_MS = 300, FONT = 6, MIN_W = 30, MAX_W = 96, MAX_CHARS = 120;
  const BUB_H = 11, BUB_DY = -38;   // from the desk x and y: the bubble sits at y-38 .. y-27, its tail points at the head below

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
  const hit = (a, b) => a.x < b.x + b.w + 1 && a.x + a.w + 1 > b.x && a.y < b.y + b.h + 1 && a.y + a.h + 1 > b.y;
  // where the bubble of a desk can stand for this text: { x, y, w, h, text } or null. It tries the full width, then narrower ones, and for each
  // a few sideways shifts, and takes the first rectangle that stays in the room and clear of every label.
  function fit(desk, text, charW, rooms, labels) {
    if (POOLS.indexOf(desk.pool) < 0 || !text) return null;
    const rm = (rooms || []).find(r => r.name === desk.pool);
    const lo = rm ? rm.x + 3 : 4, hi = rm ? rm.x + rm.w - 3 : 796;
    const full = Math.max(MIN_W, Math.min(MAX_W, Math.ceil(text.length * charW) + 6));
    const widths = [full, 72, 54, MIN_W].filter((w, i) => i === 0 || (w < full && w >= MIN_W));
    for (const w of widths) {
      const t = clip(text, Math.floor((w - 6) / charW));
      if (!t) continue;
      for (const shift of [0, -12, 12, -24, 24, -36, 36, -48, 48]) {
        const x = Math.round(desk.x - w / 2 + shift);
        if (x + 4 > desk.x || x + w - 4 < desk.x || x < lo || x + w > hi) continue;
        const r = { x, y: desk.y + BUB_DY, w, h: BUB_H };
        if (r.y < 2 || (labels || []).some(l => hit(r, l))) continue;
        return { x: r.x, y: r.y, w, h: BUB_H, text: t };
      }
    }
    return null;
  }
  // the horizontal room next to each desk (older layout helper, kept for modules and tests that call it): { side, x, w } or null
  function layout(desks, charW, rooms) {
    const out = [];
    desks.forEach(d => {
      if (POOLS.indexOf(d.pool) < 0) return;
      const f = fit(d, 'x'.repeat(MAX_CHARS), charW, rooms, []);
      if (f) out.push({ desk: d, side: 1, room: f.w, chars: Math.floor((f.w - 6) / charW) });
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

  if (typeof module !== 'undefined' && module.exports) module.exports = { clean, clip, layout, fit, window3 };

  const charW = FONT * 0.62;   // a monospace glyph is 0.6 em wide; a measured width depends on which font loaded

  let lines = new Map();   // job id -> cleaned text of the running job
  let linesVer = 0;        // counts the reads of the jobs: the text of a bubble can change while the desks do not
  let fitted = [];         // [{ desk, f }]: the desks that have a free strip above the head, rebuilt when the desks, lines or labels change
  let fittedKey = '';
  let shown = [];          // [{ job, text, x, y, w, h }] what is drawn right now
  let shownKey = '', shownAt = 0;
  let pick = () => [];

  krOffice.register({
    name: NAME,
    init(api) {
      const still = api.flag('still') === '1';
      function readJobs() {
        const next = new Map();
        api.jobs().forEach(j => {
          if (!j || j.state !== 'running' || j.activity === 'blocked' || j.activity === 'failed') return;   // a blocked or failed job gets no bubble
          const t = clean(j.last_line);
          if (t) next.set(j.id, t);
        });
        lines = next; linesVer++;
      }
      readJobs();
      api.on('tick', readJobs);
      if (typeof window !== 'undefined' && ((api.debug && api.debug(NAME)) || (api.demo && api.demo.active))) window.__krBubble = { shown: () => shown.map(b => Object.assign({}, b)) };   // for the tests: where the bubbles are drawn right now
      pick = () => {
        const desks = api.desks(), labels = api.labels ? api.labels() : [];
        let sig = 0;
        labels.forEach(l => { sig = (sig * 31 + l.x * 7 + l.y * 13 + l.w * 17 + l.h) | 0; });
        const key = desks.map(d => d.pool + d.x + ',' + d.y + (d.job || '')).join(';') + '|' + sig + '|' + linesVer;
        if (key !== fittedKey) {
          fittedKey = key; fitted = [];
          desks.forEach(d => {
            if (!d.job || !lines.has(d.job)) return;
            const f = fit(d, lines.get(d.job), charW, api.places ? api.places() : [], labels);
            if (f) fitted.push({ desk: d, f });
          });
        }
        return window3(fitted.length, api.now(), still).map(i => fitted[i]);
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
        const { x, y, w, h, text } = p.f, d = p.desk;
        shown.push({ job: d.job, text, x, y, w, h });
        ctx.globalAlpha = fade;
        api.rect(x + 1, y + 1, w, h, api.theme.shadow);
        api.rect(x, y, w, h, api.theme.paper);
        api.rect(x, y, w, 1, api.theme.ink); api.rect(x, y + h - 1, w, 1, api.theme.ink);
        api.rect(x, y, 1, h, api.theme.ink); api.rect(x + w - 1, y, 1, h, api.theme.ink);
        // the tail points down at the head
        api.rect(d.x - 1, y + h, 3, 2, api.theme.paper); api.rect(d.x - 2, y + h - 1, 5, 1, api.theme.paper); api.rect(d.x, y + h + 2, 1, 1, api.theme.paper);
        api.text(text, x + 3, y + h / 2 + 0.3, api.theme.paperInk, FONT, 'left');
        ctx.globalAlpha = 1;
      });
    },
  });
})();
