// kr-order: 40
'use strict';
// kr office module "events": visible events and character moods, driven by the event bus.
//   job:finished  confetti and a "Yay!" bubble          job:failed   a flashing red lamp, a coworker brings coffee
//   job:blocked   a stop sign at the desk               job:resumed  a small wave and "Hi!"
//   late heartbeat (a running job 60 to 90 s without one): a sweat drop      stale job: hood up, closed eyes, floating z
//   faces: a small smile after the tests pass, a frown and brows after repeated test failures, a sweat drop on the temple
//   when a running job has used 90 % of its time limit (a guess: KR_JOB_TIMEOUT is not sent to the page, see JOB_TIMEOUT)
// Effects are timed and capped; under reduced motion they are static markers. Nothing is drawn while none is active,
// and nothing while the tab is hidden. Job text is never drawn: only fixed words. A small switch (pref "events") turns it off.
// The office keeps its characters inside office.js, so this module mirrors the desk assignment (slots, role pools, the
// finished-job time to live) to find a job's desk. A job it cannot place gets no effect.
(function () {
  const NAME = 'events', MAX_FX = 8, MAX_MARKS = 24, LATE_FROM = 60, STALE_AT = 90;
  const JOB_TIMEOUT = 27000, NEAR_TIMEOUT = 0.9;   // seconds: the developer.yaml default of KR_JOB_TIMEOUT (kr-remote itself defaults to 8 h)
  const DUR = { ok: 4000, bad: 8000, block: 6000, wave: 3000 };
  const ROLES = ['ceo', 'board', 'dev', 'qa', 'research', 'ops'];
  const SLOTS = [];
  const addSlot = (pool, x, y) => SLOTS.push({ pool, x, y });
  addSlot('ceo', 88, 118);
  for (let i = 0; i < 7; i++) addSlot('board', 214 + i * 38, 106);
  [222, 267, 312].forEach(y => [58, 160, 262, 364, 466].forEach(x => addSlot('dev', x, y)));
  [58, 160, 262, 364, 466].forEach(x => addSlot('hot', x, 357));
  [546, 628, 710].forEach(x => addSlot('qa', x, 122));
  addSlot('research', 650, 248); addSlot('research', 744, 248);
  addSlot('ops', 650, 362); addSlot('ops', 744, 362);
  const fx = [], PAL = ['good', 'accent', 'info', 'bad', 'warn', 'paper'];
  for (let i = 0; i < MAX_FX; i++) fx.push({ live: false, kind: '', id: '', x: 0, y: 0, t0: 0, dur: 0, reg: null });
  let late = [], sleepy = [], happy = [], grumpy = [], hurried = [], ensureSwitch = () => {}, lamp = false;
  const role = r => (r === 'judge' ? 'board' : (ROLES.indexOf(r) >= 0 ? r : 'dev'));

  krOffice.register({
    name: NAME,
    init(api) {
      const on = () => api.prefs.get(NAME, true) !== false;
      let ttl = 600;
      if (api.demo.active) { const m = /[?&]ttl=(\d+)/.exec(location.search); if (m && Number(m[1]) > 0) ttl = Number(m[1]); }

      /* desk mirror */
      const seatOf = new Map(), occ = new Array(SLOTS.length).fill(null), fin = new Map(), gone = new Set();
      function release(id) { const i = seatOf.get(id); if (i !== undefined) { occ[i] = null; seatOf.delete(id); } }
      function syncSeats(jobs) {
        const now = Date.now(), ids = new Set(jobs.map(j => j.id));
        gone.forEach(id => { if (!ids.has(id)) gone.delete(id); });
        seatOf.forEach((i, id) => { if (!ids.has(id)) { release(id); fin.delete(id); } });
        jobs.slice().sort((a, b) => (a.id < b.id ? -1 : 1)).forEach(j => {
          if (!seatOf.has(j.id) && !gone.has(j.id)) {
            for (const pool of [role(j.role), 'hot']) {
              const i = SLOTS.findIndex((s, k) => s.pool === pool && !occ[k]);
              if (i >= 0) { occ[i] = j.id; seatOf.set(j.id, i); break; }
            }
          }
          if (j.state === 'finished' && !fin.has(j.id)) fin.set(j.id, now);
        });
        fin.forEach((t0, id) => { if (now - t0 > ttl * 1000 && seatOf.has(id)) { release(id); gone.add(id); } });
      }
      const seat = id => { const i = seatOf.get(id); return i === undefined ? null : SLOTS[i]; };

      /* timed effects: a fixed pool, no allocation while drawing */
      const LABEL = { ok: 'finished well', bad: 'failed', block: 'was blocked by the guard', wave: 'was resumed' };
      function start(kind, job, initial) {
        if (initial || !on() || document.hidden || !job) return;
        syncSeats(api.jobs());
        const s = seat(job.id);
        if (!s) return;
        ensureSwitch();
        let f = fx.find(x => x.live && x.id === job.id && x.kind === kind) || fx.find(x => !x.live);
        if (!f) return;   // capped: a burst of events shows the first ones only
        if (f.live) endFx(f);
        f.live = true; f.kind = kind; f.id = job.id; f.x = s.x; f.y = s.y; f.t0 = performance.now(); f.dur = DUR[kind];
        f.reg = api.regions.add({ id: 'fx-' + fx.indexOf(f), x: s.x - 18, y: s.y - 30, w: 36, h: 44, z: 5, cursor: 'pointer',
          label: 'Job ' + String(job.short || job.id).slice(0, 12) + ' ' + LABEL[kind] + ': open it', onClick() { api.openJob(job.id); } });
      }
      api.on('job:finished', e => start('ok', e.job, e.initial));
      api.on('job:failed', e => start('bad', e.job, e.initial));
      api.on('job:blocked', e => start('block', e.job, e.initial));
      api.on('job:resumed', e => start('wave', e.job, e.initial));

      /* moods that last while they are true: late heartbeat and stale */
      const fails = new Map();   // job id -> signature of the last failing test summary, and how many different ones were seen
      function failCount(j) {
        const t = j.tests, n = t && typeof t.failed === 'number' ? t.failed : 0;
        if (n <= 0) { fails.delete(j.id); return 0; }
        const sig = n + '/' + t.passed, was = fails.get(j.id);
        if (!was) fails.set(j.id, { sig, n: 1 + (j.resume_of ? 1 : 0) });   // a resumed job is already a second try
        else if (was.sig !== sig) { was.sig = sig; was.n++; }
        return fails.get(j.id).n;
      }
      api.on('tick', e => {
        syncSeats(e.jobs);
        const l = [], z = [], h = [], g = [], w = [], ids = new Set();
        e.jobs.forEach(j => {
          ids.add(j.id);
          const fc = j.state === 'stale' ? 0 : failCount(j), s = seat(j.id);
          if (!s) return;
          if (j.state === 'running' && typeof j.elapsed === 'number' && j.elapsed >= JOB_TIMEOUT * NEAR_TIMEOUT && j.elapsed < JOB_TIMEOUT * 1.2 && w.length < MAX_MARKS) w.push(s);
          if (j.state !== 'stale') {
            const t = j.tests;
            if (fc >= 2 && g.length < MAX_MARKS) g.push(s);
            else if (t && t.passed > 0 && t.failed === 0 && (j.exit_code === null || j.exit_code === 0) && h.length < MAX_MARKS) h.push(s);
          }
          if (j.state === 'stale' && z.length < MAX_MARKS) z.push(s);
          else if (j.state === 'running' && j.activity !== 'blocked' && typeof j.beat_age === 'number' && j.beat_age >= LATE_FROM && j.beat_age < STALE_AT && l.length < MAX_MARKS) l.push(s);
        });
        fails.forEach((v, id) => { if (!ids.has(id)) fails.delete(id); });
        late = l; sleepy = z; happy = h; grumpy = g; hurried = w;
      });
      api.on('pref', e => { if (e.key === NAME && e.value === false) fx.forEach(f => { if (f.live) endFx(f); }); });

      /* the switch: a small lamp in the gap between the office and the annex. Its button appears with the first effect or mood
         (and always while the effects are off), so a quiet office has no extra stop for the keyboard. */
      let sw = null;
      function label() { if (sw) sw.update({ label: 'Event effects are ' + (on() ? 'on' : 'off') + ': press to turn them ' + (on() ? 'off' : 'on') }); }
      ensureSwitch = () => {
        if (sw) return;
        lamp = true;
        sw = api.regions.add({ id: 'switch', x: 797, y: 2, w: 10, h: 10, z: 9, cursor: 'pointer', label: '',
          onClick() { api.prefs.set(NAME, !on()); label(); } });
        label();
      };
      api.on('pref', e => { if (e.key === NAME) label(); });
      api.on('tick', () => { if (!on() || late.length || sleepy.length || happy.length || grumpy.length || hurried.length) ensureSwitch(); });
    },

    drawFront(ctx, t, api) {
      const th = api.theme, R = api.rect, on = api.prefs.get(NAME, true) !== false;
      if (lamp) { R(799, 4, 6, 6, th.metal); R(800, 5, 4, 4, on ? th.good : th.stale); }   // the switch lamp
      if (!on || document.hidden) return;
      const red = api.reduced(), now = performance.now(), sec = now / 1000;
      for (let i = 0; i < sleepy.length; i++) drawSleeper(api, sleepy[i], sec, red);
      for (let i = 0; i < late.length; i++) drawSweat(api, late[i], sec, red);
      for (let i = 0; i < happy.length; i++) drawSmile(api, happy[i]);
      for (let i = 0; i < grumpy.length; i++) drawFrown(api, grumpy[i]);
      for (let i = 0; i < hurried.length; i++) drawTempleDrop(api, hurried[i], sec, red);
      for (let i = 0; i < fx.length; i++) {
        const f = fx[i];
        if (!f.live) continue;
        const age = (now - f.t0) / 1000;
        if (age * 1000 >= f.dur) { endFx(f); continue; }
        if (f.kind === 'ok') drawCheer(api, f, age, red);
        else if (f.kind === 'bad') drawFail(api, f, age, red);
        else if (f.kind === 'block') drawStop(api, f, age, red);
        else drawWave(api, f, age, red);
      }
    },
  });

  function endFx(f) { f.live = false; if (f.reg) { f.reg.remove(); f.reg = null; } }
  function bubble(api, x, y, str) {   // a speech bubble centred on x, its bottom edge at y
    const th = api.theme, w = str.length * 4 + 6;
    api.rect(x - w / 2 - 1, y - 10, w + 2, 10, th.paperInk); api.rect(x - w / 2, y - 9, w, 8, th.paper);
    api.rect(x - 1, y, 3, 2, th.paperInk); api.rect(x, y - 1, 1, 1, th.paper);
    api.text(str, x, y - 4.5, th.paperInk, 5);
  }
  function drawCheer(api, f, age, red) {
    const th = api.theme;
    if (age < 3) bubble(api, f.x, f.y - 36, 'Yay!');
    if (red) { for (let i = 0; i < 6; i++) api.rect(f.x - 14 + i * 5, f.y - 24 + (i % 3) * 3, 2, 2, th[PAL[i]]); return; }
    for (let i = 0; i < 18; i++) {   // deterministic pieces: a burst that falls with gravity
      const vx = ((i * 37) % 13 - 6) * 5, vy = -30 - (i * 13) % 28, a = age - (i % 3) * 0.08;
      if (a < 0) continue;
      const y = f.y - 24 + vy * a + 35 * a * a;
      if (y > f.y + 12) continue;
      api.rect(f.x + vx * a, y, i % 2 ? 2 : 1, i % 2 ? 1 : 2, th[PAL[i % 6]]);
    }
  }
  function drawFail(api, f, age, red) {
    const th = api.theme, x = f.x + 22, y = f.y - 9, lit = red || Math.floor(age * 4) % 2 === 0;
    api.rect(x - 3, y + 3, 7, 2, th.metal);
    api.rect(x - 2, y - 1, 5, 4, lit ? th.bad : th.wallDark); api.rect(x - 1, y - 2, 3, 1, lit ? th.bad : th.wallDark);
    if (lit) { api.rect(x - 1, y - 1, 1, 1, th.paper); api.rect(x - 6, y, 2, 1, th.bad); api.rect(x + 5, y, 2, 1, th.bad); api.rect(x, y - 5, 1, 2, th.bad); }
    if (red) { api.rect(f.x + 30, f.y - 6, 4, 4, th.paper); api.rect(f.x + 31, f.y - 5, 2, 2, th.floorDark); api.rect(f.x + 34, f.y - 5, 1, 2, th.paper); return; }
    // the coworker walks over from the nearer side, holds the cup out, then walks off again
    const dir = f.x > 600 ? -1 : 1, from = f.x + 24 - dir * 64, to = f.x + 24 + dir * 14, away = age > 6.4;
    let cx;
    if (age < 3) cx = from + (to - from) * (age / 3); else if (!away) cx = to; else cx = to + (from - to) * Math.min(1, (age - 6.4) / 1.6);
    const moving = age < 3 || away, step = moving ? Math.floor(age * 8) % 2 : 0, fy = f.y + 4;
    api.rect(cx - 3, fy - 3, 2, 3 - step, th.metal); api.rect(cx + 1, fy - 3, 2, 2 + step, th.metal);
    api.rect(cx - 3, fy - 9, 7, 6, th.info); api.rect(cx - 2, fy - 14, 5, 5, th.paper); api.rect(cx - 2, fy - 14, 5, 2, th.wallDark);
    const hx = cx + dir * 5;   // the cup, with a little steam
    api.rect(hx - 1, fy - 9, 4, 4, th.paper); api.rect(hx, fy - 8, 2, 2, th.floorDark); api.rect(hx + 3, fy - 8, 1, 2, th.paper);
    if (!moving && Math.floor(age * 3) % 2) api.rect(hx + 1, fy - 12, 1, 2, th.muted); else api.rect(hx, fy - 11, 1, 2, th.muted);
  }
  function drawStop(api, f, age, red) {
    const th = api.theme, wob = !red && age < 0.8 ? (Math.floor(age * 10) % 2 ? 1 : -1) : 0, tight = f.y < 160;   // boardroom desks are 38 px apart: the sign stands above
    const x = (tight ? f.x : f.x - 26) + wob, y = tight ? f.y - 36 : f.y - 12;
    if (!tight) api.rect(x - 1, y + 7, 2, 14, th.metal);
    api.rect(x - 9, y - 7, 18, 14, th.paper); api.rect(x - 7, y - 9, 14, 18, th.paper); api.rect(x - 9, y - 5, 18, 10, th.paper);
    api.rect(x - 8, y - 6, 16, 12, th.bad); api.rect(x - 6, y - 8, 12, 16, th.bad); api.rect(x - 8, y - 4, 16, 8, th.bad);
    api.text('STOP', x, y, th.paper, 5);
  }
  function drawWave(api, f, age, red) {
    const th = api.theme, up = red || Math.floor(age * 4) % 2 === 0, x = f.x + 6 + (up ? 0 : 2);
    api.rect(f.x + 5, f.y - 22, 2, 9, th.paper); api.rect(x, f.y - 27, 3, 3, th.accent);
    if (age < 2.4) bubble(api, f.x - 3, f.y - 36, 'Hi!');
  }
  /* faces: the head is 8 x 8 px at (x-4, y-20), eyes at y-17, the mouth 2 px wide at (x-1, y-13). These add pixels around
     them (the office breathes the body by 1 px, so a feature may sit a pixel off, which does not show). */
  function drawSmile(api, s) {
    const x = s.x, y = s.y;
    api.rect(x - 2, y - 14, 1, 1, '#a0524a'); api.rect(x + 1, y - 14, 1, 1, '#a0524a');   // the corners of the mouth turn up
    api.rect(x - 4, y - 14, 1, 1, '#e58f86'); api.rect(x + 3, y - 14, 1, 1, '#e58f86');   // a little colour in the cheeks
  }
  function drawFrown(api, s) {
    const x = s.x, y = s.y, th = api.theme;
    api.rect(x - 4, y - 18, 3, 1, '#111'); api.rect(x + 1, y - 18, 3, 1, '#111');   // brows right above the eyes
    api.rect(x - 2, y - 12, 1, 1, '#a0524a'); api.rect(x + 1, y - 12, 1, 1, '#a0524a');   // the corners of the mouth turn down
    api.rect(x - 4, y - 15, 1, 1, th.bad); api.rect(x + 3, y - 15, 1, 1, th.bad);   // flushed
  }
  function drawTempleDrop(api, s, sec, red) {
    const th = api.theme, d = red ? 0 : Math.floor(sec * 1.5) % 3;
    api.rect(s.x + 3, s.y - 17 + d, 1, 2, th.info); api.rect(s.x + 3, s.y - 17 + d, 1, 1, th.paper);
  }
  function drawSweat(api, s, sec, red) {
    const th = api.theme, y = s.y - 24 + (red ? 0 : Math.floor(sec * 2) % 3);
    api.rect(s.x + 7, y, 1, 1, th.info); api.rect(s.x + 6, y + 1, 3, 2, th.info); api.rect(s.x + 7, y + 1, 1, 1, th.paper);
  }
  function drawSleeper(api, s, sec, red) {
    const th = api.theme, x = s.x, y = s.y;
    api.rect(x - 4, y - 22, 10, 11, th.muted); api.rect(x - 5, y - 20, 12, 8, th.muted);   // hood up, head down
    api.rect(x - 3, y - 17, 8, 5, th.wallDark);
    api.rect(x - 2, y - 15, 2, 1, th.ink); api.rect(x + 2, y - 15, 2, 1, th.ink);   // closed eyes
    if (red) { api.text('z', x + 9, y - 40, th.stale, 6, 'left'); api.text('Z', x + 14, y - 46, th.stale, 8, 'left'); return; }
    for (let i = 0; i < 3; i++) {
      const p = (sec * 0.6 + i / 3) % 1;
      api.text('z', x + 7 + p * 8, y - 36 - p * 14, th.stale, 5 + Math.floor(p * 4), 'left');
    }
  }
})();
