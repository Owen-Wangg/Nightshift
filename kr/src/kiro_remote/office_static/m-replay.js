// kr-order: 100
'use strict';
// kr office module "replay": the timeline replay in the lower part of the gallery room.
// It builds its own list of runs from api.jobs() (copies: the live data is never touched) and replays the loaded day on a
// small stage: a character walks in at the job's start time, sits at a desk while it runs, shows its final state and walks out
// when a finished job ends. A scrubber, play, step, speed (1x to 60x) and LIVE buttons control it. While replaying, the clock
// and a REPLAY badge show the replay time; the live data keeps polling, and LIVE returns to it.
// Layout inside the room (the top 56 px stay free for the guard wall): header y+56..64, stage y+65..92, scrubber y+93..101, buttons y+103..113.
(function () {
  const ROOM = 'gallery', NAME = 'replay', PREF = 'replay';
  const SLOTS = 8, SPEEDS = [1, 2, 5, 10, 30, 60];
  const MIN_SPAN = 60000;   // the shortest day, in ms, so a single job still has a track
  // Pure model (no DOM): the runs of the day, their slots and their state at a time. Exposed as def.model for the tests.
  const model = {
    keyOf(j) {
      if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'failed';
      if (j.state === 'stale') return 'stale';
      return j.activity === 'blocked' ? 'blocked' : 'running';
    },
    build(list, roles) {
      const items = [];
      (Array.isArray(list) ? list : []).forEach(j => {
        if (!j || typeof j.id !== 'string') return;
        const s = Date.parse(j.started_at);
        if (!isFinite(s)) return;   // an old or odd job without a start time cannot be placed
        const el = typeof j.elapsed === 'number' && isFinite(j.elapsed) && j.elapsed > 0 ? j.elapsed * 1000 : 0;
        const role = j.role === 'judge' ? 'board' : j.role;
        items.push({ id: j.id, short: String(j.short || j.id.slice(-4)).slice(0, 4), col: (roles && roles[role]) || (roles && roles.dev) || '#3d8bd9',
          s, e: s + el, open: j.state !== 'finished', key: model.keyOf(j), slot: -1 });
      });
      items.sort((a, b) => (a.s - b.s) || (a.id < b.id ? -1 : 1));
      let lo = 0, hi = 0;
      if (items.length) {
        lo = items[0].s; hi = lo;
        items.forEach(it => { if (it.e > hi) hi = it.e; });
        if (hi - lo < MIN_SPAN) hi = lo + MIN_SPAN;
      }
      const walk = Math.max(3000, Math.min(600000, (hi - lo) / 120));   // how long a walk in or out lasts, in replay time
      const free = new Array(SLOTS).fill(-Infinity);
      items.forEach(it => {   // the lowest desk that is free when the job starts; more than SLOTS at once: the rest is only counted
        for (let k = 0; k < SLOTS; k++) {
          if (free[k] <= it.s) { it.slot = k; free[k] = it.open ? Infinity : it.e + walk; break; }
        }
      });
      const ev = [];
      items.forEach(it => { ev.push(it.s); if (!it.open) ev.push(it.e); });
      ev.sort((a, b) => a - b);
      return { items, lo, hi, walk, events: Float64Array.from(ev) };
    },
    // the state of an item at time t: '' (not there), running, blocked, done, failed or stale; ph is the walk progress 0..1
    stateAt(m, it, t) {
      if (t < it.s) return '';
      if (t < it.e) return 'running';
      if (it.open) return it.key;
      return t < it.e + m.walk ? it.key : '';
    },
    snapshot(m, t) {   // for tests and for the screen reader: who is there and in which state
      const out = [];
      m.items.forEach(it => { const st = model.stateAt(m, it, t); if (st) out.push({ id: it.id, state: st, slot: it.slot }); });
      return out;
    },
  };

  const def = {
    name: NAME,
    model,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const rx = room.x, ry = room.y, rw = room.w;
      const cv = document.getElementById('cv');
      const STATE_COL = { running: th.info, blocked: th.blocked, done: th.good, failed: th.bad, stale: th.stale };
      const TX0 = rx + 8, TX1 = rx + rw - 8, TY = ry + 93, TH = 8;   // the scrubber track (its hit area is TH tall)
      const SY = ry + 70, DOORX = rx + 10, SLOT0 = rx + 30, SLOTW = 19;
      let m = model.build([], th.roles);
      let on = api.prefs.get(PREF, true) !== false;
      let replaying = false, playing = false, t = 0, speed = 3, dragging = false;
      let lastNow = 0, lastCheck = -1e9, visible = true, clockSec = -1, clockStr = '', over = 0, regs = null;
      const SPEED_LABELS = SPEEDS.map(v => 'Replay speed ' + v + 'x, press to change');
      let lastLabel = '', lastSpeedLabel = '', lastPlayLabel = '';

      // a visually hidden status line for screen readers; it changes on actions, never every frame
      api.css('#kr-replay-status{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}');
      const status = api.el('div', { id: 'kr-replay-status', role: 'status', 'aria-live': 'polite' });
      (document.getElementById('regions') || document.body).appendChild(status);

      const pad = n => (n < 10 ? '0' : '') + n;
      function clock(ms) {   // MM-DD HH:MM:SS in local time, rebuilt once a second
        const sec = Math.floor(ms / 1000);
        if (sec === clockSec) return clockStr;
        const d = new Date(sec * 1000);
        clockSec = sec;
        clockStr = pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
        return clockStr;
      }
      function say() {
        const n = replaying ? model.snapshot(m, t).length : Math.min(SLOTS, m.items.length);
        status.textContent = m.items.length ? (replaying ? 'Replay at ' + clock(t) + ', speed ' + SPEEDS[speed] + 'x, ' + (playing ? 'playing' : 'paused')
          : 'Live') + ', ' + n + ' of ' + m.items.length + ' jobs shown' : 'Replay: no jobs with a start time to replay';
        clockSec = -1;
      }
      function nextEvent(from) {
        const ev = m.events;
        for (let i = 0; i < ev.length; i++) if (ev[i] > from + 1) return ev[i];
        return m.hi;
      }
      function prevEvent(from) {
        const ev = m.events;
        for (let i = ev.length - 1; i >= 0; i--) if (ev[i] < from - 1) return ev[i];
        return m.lo;
      }
      function enter() { if (!replaying) { replaying = true; t = m.lo; } }
      function step(dir) {
        if (!m.items.length) return;
        enter(); playing = false;
        t = dir > 0 ? nextEvent(t) : prevEvent(t);
        say();
      }
      function togglePlay() {
        if (!m.items.length) return;
        if (api.reduced()) { step(1); return; }   // no continuous motion: play steps to the next event
        enter();
        if (!playing && t >= m.hi) t = m.lo;
        playing = !playing; lastNow = performance.now();
        say();
      }
      function cycleSpeed() { speed = (speed + 1) % SPEEDS.length; say(); }
      function goLive() { if (!replaying) return; replaying = false; playing = false; dragging = false; say(); }
      function seek(clientX) {
        const r = cv.getBoundingClientRect(), x = (clientX - r.left) / r.width * api.world.w;
        const f = Math.max(0, Math.min(1, (x - TX0) / (TX1 - TX0)));
        enter(); t = m.lo + f * (m.hi - m.lo);
      }

      function addRegions() {
        if (regs) return;
        const bx = [rx + 8, rx + 26, rx + 44, rx + 62, rx + 92], bw = [16, 16, 16, 28, 40], by = ry + 103, bh = 10;
        const mk = (id, i, label, onClick) => api.regions.add({ id, x: bx[i], y: by, w: bw[i], h: bh, label, onClick, cursor: 'pointer', z: 2 });
        regs = {
          prev: mk('replay-prev', 0, 'Replay: previous event', () => step(-1)),
          play: mk('replay-play', 1, 'Replay: play', togglePlay),
          next: mk('replay-next', 2, 'Replay: next event', () => step(1)),
          speed: mk('replay-speed', 3, 'Replay speed', cycleSpeed),
          live: mk('replay-live', 4, 'Replay: back to live', goLive),
          track: api.regions.add({ id: 'replay-track', x: TX0 - 2, y: TY - 1, w: TX1 - TX0 + 4, h: TH + 2, z: 1, cursor: 'ew-resize',
            label: 'Replay timeline: click to jump, Enter for the next event', onClick(e) { if (e.via === 'keyboard') step(1); } }),
        };
      }
      function dropRegions() {
        if (!regs) return;
        Object.keys(regs).forEach(k => regs[k].remove());
        regs = null; replaying = false; playing = false; dragging = false;
      }
      let tog = null;
      function applyOn() {
        if (tog) tog.update({ label: on ? 'Replay: hide' : 'Replay: show' });
        if (on) { addRegions(); m = model.build(api.jobs(), th.roles); } else dropRegions();
        say();
      }
      tog = api.regions.add({ id: 'replay-toggle', x: rx + rw - 36, y: ry + 103, w: 30, h: 10, z: 2, cursor: 'pointer', label: 'Replay: hide',
        onClick() { on = !on; api.prefs.set(PREF, on); } });
      api.on('pref', e => { if (e.key === PREF) { on = e.value !== false; applyOn(); } });
      api.on('tick', e => {
        if (!on || !e.changed) return;
        m = model.build(e.jobs, th.roles);
        if (replaying) t = Math.max(m.lo, Math.min(m.hi, t));   // the live data keeps coming: the replay keeps its time
        if (!m.items.length) { replaying = false; playing = false; }
        if (!replaying) say();   // the status line only changes here and on actions, never every frame
      });
      // mouse scrubbing: the region's click carries no position, so the pointer is read here (and ignored once the module is off)
      cv.addEventListener('pointerdown', ev => {
        if (!on || !regs || ev.button !== 0 || !krOffice.api(NAME) || !m.items.length) return;
        const r = cv.getBoundingClientRect(), x = (ev.clientX - r.left) / r.width * api.world.w, y = (ev.clientY - r.top) / r.height * api.world.h;
        if (x < TX0 - 2 || x > TX1 + 2 || y < TY - 1 || y > TY + TH + 1) return;
        dragging = true;
        try { cv.setPointerCapture(ev.pointerId); } catch (e) { /* no capture: the drag still works inside the canvas */ }
        seek(ev.clientX); lastNow = performance.now();
      });
      cv.addEventListener('pointermove', ev => { if (dragging && krOffice.api(NAME)) seek(ev.clientX); });
      const endDrag = () => { if (dragging) { dragging = false; if (krOffice.api(NAME)) say(); } };
      cv.addEventListener('pointerup', endDrag); cv.addEventListener('pointercancel', endDrag);
      applyOn();

      function onScreen() {   // is any of the room on screen? Checked twice a second, not every frame
        if (document.hidden) return false;
        const r = cv.getBoundingClientRect(), s = r.width / api.world.w;
        return r.left + (rx + rw) * s > 0 && r.left + rx * s < window.innerWidth && r.top + (ry + room.h) * s > 0 && r.top + ry * s < window.innerHeight;
      }
      // a character: cx centre, y top. walking selects the leg frame.
      function sprite(cx, y, col, key, leg) {
        const body = key === 'stale' ? th.stale : col;
        api.rect(cx - 3, y + 8, 2, 2, th.wallDark); api.rect(cx + 1, y + 8 - leg, 2, 2 + leg, th.wallDark);
        api.rect(cx - 3, y + 3, 6, 5, body); api.rect(cx - 2, y, 4, 3, th.paper);
        api.rect(cx - 1, y - 4, 3, 3, STATE_COL[key]);
      }
      function arrow(x, y, dir, c) {   // a small triangle pointing right (1) or left (-1), 4 wide
        for (let i = 0; i < 7; i++) { const w = i < 4 ? i + 1 : 7 - i; api.rect(dir > 0 ? x : x + 4 - w, y + i, w, 1, c); }
      }
      function button(i, c) { const x = [rx + 8, rx + 26, rx + 44, rx + 62, rx + 92][i], w = [16, 16, 16, 28, 40][i]; api.rect(x, ry + 103, w, 10, th.panelEdge); api.rect(x + 1, ry + 104, w - 2, 8, c || th.panel); return x; }
      function drawStage(now) {
        api.rect(rx + 4, ry + 65, rw - 8, 28, th.metal); api.rect(rx + 4, ry + 65, rw - 8, 1, th.panelEdge);
        api.rect(rx + 4, ry + 70, 7, 18, th.floorDark); api.rect(rx + 5, ry + 71, 5, 16, th.floor);   // the door
        if (!m.items.length) { api.text('no jobs to replay', rx + rw / 2, ry + 79, th.muted, 6, 'center'); return; }
        const red = api.reduced(), items = m.items, n = items.length;
        over = 0;
        if (!replaying) {   // live: the newest jobs, seated in their current state
          let k = 0;
          for (let i = Math.max(0, n - SLOTS); i < n; i++, k++) {
            const it = items[i], cx = SLOT0 + k * SLOTW;
            api.rect(cx - 6, SY + 10, 12, 2, th.floorDark);
            sprite(cx, SY, it.col, it.key, 0);
            api.text(it.short, cx, SY + 17, th.muted, 5, 'center');
          }
          if (n > SLOTS) api.text('+' + (n - SLOTS), rx + rw - 8, SY + 5, th.muted, 5, 'right');
          return;
        }
        for (let k = 0; k < SLOTS; k++) api.rect(SLOT0 + k * SLOTW - 6, SY + 10, 12, 2, th.floorDark);
        const walk = m.walk;
        for (let i = 0; i < n; i++) {
          const it = items[i];
          if (t < it.s || (!it.open && t >= it.e + walk)) continue;
          if (it.slot < 0) { over++; continue; }
          const sx = SLOT0 + it.slot * SLOTW;
          let cx = sx, moving = false, key = t < it.e ? 'running' : it.key;
          if (!red) {
            if (t < it.s + walk) { cx = DOORX + (sx - DOORX) * ((t - it.s) / walk); moving = true; }
            else if (!it.open && t >= it.e) { cx = sx + (DOORX - sx) * ((t - it.e) / walk); moving = true; }
          }
          const leg = moving && (Math.floor((t - it.s) / (walk / 8)) & 1) ? 1 : 0;
          sprite(Math.round(cx), SY, it.col, key, leg);
          if (!moving) api.text(it.short, sx, SY + 17, th.muted, 5, 'center');
        }
        if (over) api.text('+' + over, rx + rw - 8, SY + 5, th.muted, 5, 'right');
      }
      function drawHeader(now) {
        if (replaying) {
          api.rect(rx + 6, ry + 55, 38, 9, th.bad); api.rect(rx + 7, ry + 56, 36, 7, th.panel);
          api.rect(rx + 9, ry + 58, 3, 3, th.bad);
          api.text('REPLAY', rx + 14, ry + 60, th.ink, 6, 'left');
          api.text(clock(t), rx + rw - 6, ry + 60, th.accent, 6, 'right');
        } else {
          api.rect(rx + 8, ry + 58, 3, 3, th.good);
          api.text('LIVE', rx + 14, ry + 60, th.muted, 6, 'left');
          api.text(clock(api.now()), rx + rw - 6, ry + 60, th.muted, 6, 'right');
        }
      }
      function drawTrack() {
        api.rect(TX0, TY + 3, TX1 - TX0, 2, th.panelEdge);
        if (!m.items.length) return;
        const span = m.hi - m.lo, w = TX1 - TX0;
        const f = replaying ? (t - m.lo) / span : 1;
        if (replaying) api.rect(TX0, TY + 3, w * f, 2, th.accent);
        const items = m.items;
        for (let i = 0; i < items.length; i++) api.rect(TX0 + w * (items[i].s - m.lo) / span, TY + 1, 1, 2, items[i].col);   // a tick where a job starts
        if (replaying) { api.rect(TX0 + w * f - 1, TY, 3, TH, th.ink); api.rect(TX0 + w * f, TY + 1, 1, TH - 2, th.accent); }
      }
      function drawButtons() {
        const act = replaying && m.items.length ? th.ink : th.muted;
        let x = button(0);   // previous event: bar and a left arrow
        api.rect(x + 4, ry + 105, 1, 6, act); arrow(x + 7, ry + 104, -1, act);
        x = button(1);   // play or pause
        if (playing) { api.rect(x + 5, ry + 105, 2, 6, th.ink); api.rect(x + 9, ry + 105, 2, 6, th.ink); } else arrow(x + 6, ry + 104, 1, th.ink);
        x = button(2);   // next event
        arrow(x + 4, ry + 104, 1, act); api.rect(x + 10, ry + 105, 1, 6, act);
        x = button(3);
        api.text(SPEEDS[speed] + 'x', x + 14, ry + 108, th.accent, 6, 'center');
        x = button(4, replaying ? th.good : th.panel);
        api.text('LIVE', x + 20, ry + 108, replaying ? th.paperInk : th.good, 6, 'center');
        drawToggle();
      }
      function drawToggle() {
        const x = rx + rw - 36;
        api.rect(x, ry + 103, 30, 10, th.panelEdge); api.rect(x + 1, ry + 104, 28, 8, th.panel);
        api.text(on ? 'hide' : 'replay', x + 15, ry + 108, th.muted, 5, 'center');
      }
      function labels() {   // region labels follow the state; they are set only when the text changes
        if (!regs) return;
        const pl = api.reduced() ? 'Replay: step to the next event' : (playing ? 'Replay: pause' : 'Replay: play');
        if (pl !== lastPlayLabel) { lastPlayLabel = pl; regs.play.update({ label: pl }); }
        const sp = SPEED_LABELS[speed];
        if (sp !== lastSpeedLabel) { lastSpeedLabel = sp; regs.speed.update({ label: sp }); }
        const lv = replaying ? 'Replay: back to live' : 'Replay: showing live';
        if (lv !== lastLabel) { lastLabel = lv; regs.live.update({ label: lv }); }
      }
      def.drawFront = function (ctx, now, a) {
        const wall = performance.now();
        if (wall - lastCheck > 500) { lastCheck = wall; visible = onScreen(); }
        if (!visible) { lastNow = wall; return; }   // off screen or the tab is hidden: no work, and the replay clock waits
        if (!on) { drawToggle(); return; }
        if (playing && !api.reduced()) {
          t += Math.min(250, wall - lastNow) * SPEEDS[speed];
          if (t >= m.hi) { t = m.hi; playing = false; say(); }
        }
        lastNow = wall;
        labels();
        drawStage(wall); drawHeader(wall); drawTrack(); drawButtons();
      };
    },
  };
  krOffice.register(def);
})();
