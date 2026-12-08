// kr-order: 80
'use strict';
// kr office module "mailroom": the mail room, a cat and the plants.
//   - A resumed job (resume_of) and a flow or fan handoff (batch:new, batch:done) send a small envelope along the
//     corridor between a desk and the mail room tray. The board in the mail room lists the latest resumes; click it
//     (or press Enter on it) for a panel.
//   - A cat wanders the aisles of the open office and sleeps next to the busiest running job's desk.
//   - Plants in the office and the mail room droop when nothing has run for a day.
// Pref "mailroom" (default on) switches it all off; the mail room then shows only a small sign that turns it back on.
// Everything drawn here comes from api.jobs() and the event bus; nothing is read from the network. Job text is drawn on
// the canvas or put in the panel with textContent only.
(function () {
  const ROOM = 'mailroom', NAME = 'mailroom', PREF = 'mailroom';
  const HOUR = 3600 * 1000, ROWS_SHOWN = 4, ROWS_PANEL = 12, POOL = 10, SPEED = 150, DWELL = 0.9;
  // Desk slots in the order office.js claims them (a role's own pool, then the hot desks). Used only to guess where a
  // job sits so that an envelope can leave from its desk; a wrong guess just moves the start of the flight.
  const POOLS = { ceo: [[88, 118]], board: [], dev: [], hot: [], qa: [[546, 122], [628, 122], [710, 122]], research: [[650, 248], [744, 248]], ops: [[650, 362], [744, 362]] };
  for (let i = 0; i < 7; i++) POOLS.board.push([214 + i * 38, 106]);
  [222, 267, 312].forEach(y => [58, 160, 262, 364, 466].forEach(x => POOLS.dev.push([x, y])));
  [58, 160, 262, 364, 466].forEach(x => POOLS.hot.push([x, 357]));
  const LOBBY = [560, 310];
  // The aisles of the open office between the rows of desks: the cat only walks on them.
  const AISLE_X = [109, 211, 313, 415, 517], AISLE_Y = [248, 293, 338, 382];
  const CORRIDOR_Y = 129;   // the gap between the war room and the lounge: envelopes fly along it
  const PLANT_SPOTS = [[12, 206], [790, 206]];

  const norm = r => (r === 'judge' ? 'board' : (POOLS[r] && r !== 'hot' ? r : 'dev'));
  const shortOf = id => { const s = String(id || '').split('-').pop(); return /^[0-9a-f]{3,8}$/.test(s) ? s : '?'; };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function fmtAge(ms) {
    const h = Math.floor(ms / HOUR);
    return h >= 48 ? Math.floor(h / 24) + ' days' : (h >= 1 ? h + ' h' : 'under an hour');
  }

  let M = null;
  krOffice.register({
    name: NAME,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const rx = room.x, ry = room.y;
      const TRAY = [rx + 72, ry + 66];                 // where envelopes arrive and leave
      let on = api.prefs.get(PREF, true) !== false;
      let visible = true;
      let jobs = [], desks = new Map(), resumes = [], sentCount = 0;
      let plantLevel = 0, plantAge = 0, plantKnown = false;
      let busyDesk = null;                              // [x, y] of the busiest running job's desk, or null
      let demoNext = 0;

      /* ------------------------------------------------------------ data */
      function layoutDesks() {   // job id -> [x, y] of its guessed desk
        desks = new Map();
        const taken = { ceo: 0, board: 0, dev: 0, hot: 0, qa: 0, research: 0, ops: 0 };
        let lobby = 0;
        jobs.slice().sort((a, b) => (a.id < b.id ? -1 : 1)).forEach(j => {
          for (const pool of [norm(j.role), 'hot']) {
            if (taken[pool] < POOLS[pool].length) { desks.set(j.id, POOLS[pool][taken[pool]++]); return; }
          }
          desks.set(j.id, [LOBBY[0] + (lobby++ % 3) * 14, LOBBY[1]]);
        });
      }
      function jobState(j) {
        if (j.state === 'finished') return j.exit_code === 0 ? th.good : th.bad;
        if (j.state === 'stale') return th.stale;
        return j.activity === 'blocked' ? th.blocked : th.info;
      }
      function readJobs(list, now) {
        jobs = Array.isArray(list) ? list.filter(j => j && typeof j.id === 'string') : [];
        layoutDesks();
        resumes = jobs.filter(j => typeof j.resume_of === 'string' && j.resume_of).sort((a, b) => (a.id < b.id ? 1 : -1)).slice(0, ROWS_PANEL)
          .map(j => ({ id: j.id, short: shortOf(j.id), from: shortOf(j.resume_of), color: jobState(j), summary: String(j.summary || '').replace(/\s+/g, ' ').slice(0, 60) }));
        // busiest running job: most tool calls, sub-agents counting triple
        let best = null, score = -1;
        jobs.forEach(j => {
          if (j.state !== 'running' || j.activity === 'blocked') return;
          const s = (Number(j.tools) || 0) + 3 * (Number(j.subagents) || 0);
          if (s > score) { score = s; best = j; }
        });
        busyDesk = best ? desks.get(best.id) || null : null;
        readPlants(now);
      }
      function readPlants(now) {   // how long ago did anything last run?
        let last = 0, running = false;
        jobs.forEach(j => {
          if (j.state === 'running') running = true;
          const t0 = Date.parse(j.started_at);
          if (isFinite(t0)) last = Math.max(last, t0 + (Number(j.elapsed) > 0 ? Number(j.elapsed) * 1000 : 0));
        });
        plantKnown = jobs.length > 0 && (running || last > 0);
        plantAge = !plantKnown || running ? 0 : Math.max(0, now - last);
        const forced = api.demo.active && { thirsty: 1, wilted: 2, dead: 3 }[api.flag('plants')];
        if (forced) { plantKnown = true; plantAge = [0, 18 * HOUR, 30 * HOUR, 80 * HOUR][forced]; }
        plantLevel = plantAge >= 72 * HOUR ? 3 : (plantAge >= 24 * HOUR ? 2 : (plantAge >= 12 * HOUR ? 1 : 0));
        refreshRegions();
      }
      const deskOf = id => desks.get(id) || LOBBY;

      /* ------------------------------------------------------------ envelopes (a fixed pool, no allocation per frame) */
      const mail = [];
      for (let i = 0; i < POOL; i++) mail.push({ live: false, t0: 0, pts: null, len: 0, total: 0, color: th.accent });
      function path(from, to) {   // desk <-> tray: up to the corridor, along it, down into the room
        const fx = from[0], fy = from[1] - 10, tx = to[0], ty = to[1];
        return [fx, fy, fx, CORRIDOR_Y, tx, CORRIDOR_Y, tx, ty];
      }
      function send(from, to, color, delay) {
        if (api.reduced() || !on) return 0;
        const m = mail.find(e => !e.live);
        if (!m) return 0;
        const pts = path(from, to);
        let total = 0;
        for (let i = 2; i < pts.length; i += 2) total += Math.abs(pts[i] - pts[i - 2]) + Math.abs(pts[i + 1] - pts[i - 1]);
        m.live = true; m.pts = pts; m.total = total; m.color = color; m.t0 = performance.now() / 1000 + (delay || 0);
        return total / SPEED;   // seconds of flight
      }
      function drawEnvelope(x, y, color) {
        x = Math.round(x) - 3; y = Math.round(y) - 2;
        api.rect(x + 1, y + 1, 7, 5, th.shadow);
        api.rect(x, y, 7, 5, th.paper);
        api.rect(x, y, 7, 1, th.muted); api.rect(x, y + 4, 7, 1, th.muted); api.rect(x, y, 1, 5, th.muted); api.rect(x + 6, y, 1, 5, th.muted);
        api.rect(x + 1, y + 1, 1, 1, th.muted); api.rect(x + 2, y + 2, 1, 1, th.muted); api.rect(x + 3, y + 2, 1, 1, th.muted);
        api.rect(x + 4, y + 2, 1, 1, th.muted); api.rect(x + 5, y + 1, 1, 1, th.muted);
        api.rect(x + 3, y + 3, 1, 1, color);   // the seal: its colour says why the envelope was sent
      }
      function flyEnvelopes(t) {
        const now = performance.now() / 1000;
        for (let k = 0; k < mail.length; k++) {
          const m = mail[k];
          if (!m.live) continue;
          const d = (now - m.t0) * SPEED;
          if (d < 0) continue;
          if (d >= m.total) { m.live = false; sentCount++; continue; }
          let left = d;
          for (let i = 2; i < m.pts.length; i += 2) {
            const sx = m.pts[i - 2], sy = m.pts[i - 1], ex = m.pts[i], ey = m.pts[i + 1];
            const seg = Math.abs(ex - sx) + Math.abs(ey - sy);
            if (left <= seg || i === m.pts.length - 2) {
              const f = seg > 0 ? Math.min(1, left / seg) : 1;
              drawEnvelope(sx + (ex - sx) * f, sy + (ey - sy) * f + (Math.floor(now * 8) % 2 ? -1 : 0), m.color);
              break;
            }
            left -= seg;
          }
        }
      }
      const toTray = (job, color) => send(deskOf(job.id), TRAY, color, 0);
      const fromTray = (job, color, delay) => send(TRAY, deskOf(job.id), color, delay);

      /* ------------------------------------------------------------ events */
      function reload() { readJobs(api.jobs(), api.now()); }
      api.on('tick', e => { if (e.changed || !jobs.length) readJobs(e.jobs, e.now); else readPlants(e.now); });
      api.on('job:resumed', e => {
        reload();
        if (e.initial || !on || !e.job) return;
        const parent = e.parent || { id: e.job.resume_of };
        const out = toTray(parent, th.accent);
        if (out) fromTray(e.job, th.accent, out + DWELL);
      });
      api.on('batch:new', e => { reload(); if (!e.initial && on && e.job) fromTray(e.job, th.info, 0); });
      api.on('batch:done', e => { reload(); if (!e.initial && on && e.job) toTray(e.job, th.good); });
      api.on('pref', e => { if (e.key === PREF) { on = e.value !== false; if (!on) mail.forEach(m => { m.live = false; }); refreshRegions(); } });

      /* ------------------------------------------------------------ regions */
      const board = { x: rx + 6, y: ry + 6, w: room.w - 12, h: 50 };
      let boardRegion = null;
      const plantRegions = [];
      function plantWord() { return ['fresh', 'thirsty', 'wilted', 'dried out'][plantLevel]; }
      function refreshRegions() {
        if (!boardRegion) return;
        boardRegion.update({ label: on ? 'Mail room board: ' + (resumes.length ? resumes.length + (resumes.length === 1 ? ' resumed job, latest ' : ' resumed jobs, latest ') + resumes[0].short + ' continues ' + resumes[0].from : 'no resumed jobs yet') + '. Press Enter for the list.'
          : 'Mail room is off. Press Enter to open its settings.' });
        plantRegions.forEach(r => r.update({ label: on ? 'Plant: ' + plantWord() + '. Press Enter for details.' : 'Plant (mail room is off)' }));
      }
      function openPanel() {
        api.panel.open({
          title: 'Mail room',
          build(el) {
            const box = api.el('label', { className: 'kr-mail-pref' }, [
              api.el('input', { type: 'checkbox', checked: on, on: { change: ev => api.prefs.set(PREF, !!ev.target.checked) } }), ' Show envelopes, the cat and the plants']);
            el.appendChild(box);
            if (!on) { el.appendChild(api.el('p', { text: 'The mail room is switched off. Tick the box to show it again.' })); return; }
            el.appendChild(api.el('p', { text: resumes.length ? 'Latest resumed jobs, newest first. Choose one to open it.' : 'No job in the list was resumed from another one yet.' }));
            const list = api.el('ul', { className: 'kr-mail-list' });
            resumes.forEach(r => {
              list.appendChild(api.el('li', {}, [api.el('button', { type: 'button', text: r.short + ' continues ' + r.from + (r.summary ? ': ' + r.summary : ''),
                'aria-label': 'Open job ' + r.short, on: { click: () => { const p = api.panel; p.close(); api.openJob(r.id); } } })]));
            });
            el.appendChild(list);
            el.appendChild(api.el('p', { text: 'Envelopes show a resume (gold seal), a flow or fan batch that starts (blue) and one that finishes (green). ' +
              (api.reduced() ? 'Reduced motion is on: envelopes and the cat stay still.' : 'They fly from the desk of the job to the mail room tray.') }));
            el.appendChild(api.el('p', { text: 'Plants: ' + plantWord() + (plantKnown ? '. Last job activity: ' + (plantAge < HOUR ? 'now' : fmtAge(plantAge) + ' ago') + '. They droop after a day without a job.' : '. No job data yet.') }));
          },
        });
      }
      boardRegion = api.regions.add({ id: 'board', x: board.x, y: board.y, w: board.w, h: board.h, label: 'Mail room board', onClick: openPanel });
      PLANT_SPOTS.forEach((p, i) => plantRegions.push(api.regions.add({ id: 'plant' + i, x: p[0] - 7, y: p[1] - 18, w: 14, h: 20, label: 'Plant', onClick: openPanel })));
      api.css('.kr-mail-list{list-style:none;margin:6px 0;padding:0}.kr-mail-list button{width:100%;text-align:left;margin:2px 0;cursor:pointer}.kr-mail-pref{display:block;margin-bottom:8px}');
      refreshRegions();

      /* ------------------------------------------------------------ the room, the board and the plants */
      if (typeof IntersectionObserver === 'function') {
        const cv = document.getElementById('cv');
        if (cv) new IntersectionObserver(list => { visible = list[list.length - 1].isIntersecting; }).observe(cv);
      }
      function drawPlant(x, y, level) {   // x: centre, y: the foot of the pot
        const leaf = [th.good, th.good, th.warn, th.floorDark][level], leaf2 = [th.good, th.warn, th.floorDark, th.stale][level];
        api.rect(x - 4, y - 5, 8, 5, th.floorDark); api.rect(x - 5, y - 6, 10, 2, th.carpet); api.rect(x - 3, y - 1, 6, 1, th.wallDark);
        const stem = level >= 2 ? 3 : 6, lean = level === 3 ? 3 : (level === 2 ? 2 : 0);
        api.rect(x, y - 6 - stem, 1, stem, leaf);
        if (level < 2) {   // upright leaves
          api.rect(x - 4, y - 12, 3, 2, leaf); api.rect(x + 2, y - 13, 3, 2, leaf2); api.rect(x - 2, y - 14, 4, 2, leaf); api.rect(x - 1, y - 15, 2, 1, leaf2);
          if (level === 1) { api.rect(x - 5, y - 11, 1, 2, leaf2); api.rect(x + 5, y - 12, 1, 2, leaf2); }
        } else {   // leaves hang down
          api.rect(x + lean, y - 11, 1, 2, leaf); api.rect(x - 4, y - 10, 4, 2, leaf); api.rect(x - 5, y - 8, 2, 4, leaf2);
          api.rect(x + 1, y - 10, 4, 2, leaf); api.rect(x + 4, y - 8, 2, 4, leaf2);
          if (level === 3) api.rect(x - 1, y - 4, 3, 1, leaf2);   // a fallen leaf
        }
      }
      PLANT_SPOTS.forEach(p => { api.scene.add({ y: p[1], draw() { if (on && visible) drawPlant(p[0], p[1], plantLevel); } }); });

      function drawRoom() {
        // board
        api.rect(board.x - 1, board.y - 1, board.w + 2, board.h + 2, th.floorDark);
        api.rect(board.x, board.y, board.w, board.h, th.wallDark);
        api.text('RESUMED JOBS', board.x + 4, board.y + 6, th.accent, 5, 'left');
        if (!resumes.length) api.text('no resumes yet', board.x + 4, board.y + 20, th.muted, 5, 'left');
        for (let i = 0; i < ROWS_SHOWN && i < resumes.length; i++) {
          const r = resumes[i], y = board.y + 15 + i * 8;
          api.rect(board.x + 4, y - 2, 3, 3, r.color);
          api.text(r.short + '<' + r.from, board.x + 10, y, th.ink, 5, 'left');
          api.text(r.summary.slice(0, 24), board.x + 50, y, th.muted, 5, 'left');
        }
        // pigeonholes, one letter in a slot per resume
        const sx = rx + 6, sy = ry + 62;
        api.rect(sx - 1, sy - 1, 38, 30, th.floorDark);
        for (let r = 0; r < 3; r++) for (let c = 0; c < 4; c++) {
          const x = sx + c * 9, y = sy + r * 9;
          api.rect(x, y, 8, 8, th.wall);
          if (r * 4 + c < resumes.length) { api.rect(x + 1, y + 3, 6, 4, th.paper); api.rect(x + 3, y + 4, 2, 1, resumes[r * 4 + c].color); }
        }
        // the sorting table with its tray: a pile for every resume, at most four
        api.rect(rx + 50, ry + 70, 44, 5, th.floorDark); api.rect(rx + 52, ry + 75, 3, 12, th.floorDark); api.rect(rx + 89, ry + 75, 3, 12, th.floorDark);
        api.rect(rx + 58, ry + 66, 28, 4, th.metal);
        for (let i = 0; i < Math.min(4, resumes.length); i++) drawEnvelope(rx + 63 + i * 6, ry + 65 - (i % 2), resumes[i].color);
        // a post box for the outgoing mail
        api.rect(rx + 108, ry + 62, 18, 24, th.bad); api.rect(rx + 108, ry + 62, 18, 3, th.wallDark); api.rect(rx + 111, ry + 68, 12, 2, th.ink);
        api.rect(rx + 112, ry + 86, 3, 3, th.wallDark); api.rect(rx + 119, ry + 86, 3, 3, th.wallDark);
        drawPlant(rx + 133, ry + 106, plantLevel);
        api.text('MAIL ROOM', rx + 72, ry + 108, th.muted, 5, 'center');
        if (sentCount > 0) api.text(String(sentCount) + ' sent', rx + 72, ry + 98, th.muted, 5, 'center');
      }

      /* ------------------------------------------------------------ the cat */
      const cat = { x: AISLE_X[3], y: AISLE_Y[1], tx: AISLE_X[3], ty: AISLE_Y[1], mode: 'sleep', until: 0, dir: 1, stops: 0, seed: 7, step: 0 };
      const rnd = () => { cat.seed = (Math.imul(cat.seed, 1103515245) + 12345) >>> 0; return cat.seed / 4294967296; };
      function nearestCrossing(p) {
        let bx = AISLE_X[0], by = AISLE_Y[0], bd = 1e9;
        AISLE_X.forEach(x => AISLE_Y.forEach(y => { const d = (x - p[0]) * (x - p[0]) + (y - p[1]) * (y - p[1]); if (d < bd) { bd = d; bx = x; by = y; } }));
        return [bx, by];
      }
      function bed() { return busyDesk ? nearestCrossing([busyDesk[0] + 51, busyDesk[1] + 26]) : [AISLE_X[4], AISLE_Y[1]]; }
      function chooseNext(now) {
        cat.stops++;
        const b = bed();
        if (cat.stops % 4 === 0 || (busyDesk && cat.mode === 'wake')) { cat.tx = b[0]; cat.ty = b[1]; cat.mode = 'toBed'; }
        else { cat.tx = AISLE_X[Math.floor(rnd() * AISLE_X.length)]; cat.ty = AISLE_Y[Math.floor(rnd() * AISLE_Y.length)]; cat.mode = 'walk'; }
        cat.until = now;
      }
      function moveCat(now, dt) {
        const b = bed();
        if (api.reduced()) { cat.x = cat.tx = b[0]; cat.y = cat.ty = b[1]; cat.mode = 'sleep'; return; }
        if (cat.mode === 'sleep') {
          if (cat.tx !== b[0] || cat.ty !== b[1]) { if (busyDesk) { cat.mode = 'wake'; cat.until = now + 0.5; } cat.tx = b[0]; cat.ty = b[1]; }
          else if (now > cat.until && cat.until > 0) chooseNext(now);
          if (cat.mode === 'sleep' && cat.until === 0) cat.until = now + 25 + rnd() * 25;
          return;
        }
        if (cat.mode === 'sit' || cat.mode === 'wake') { if (now >= cat.until) chooseNext(now); return; }
        const dx = cat.tx - cat.x, dy = cat.ty - cat.y, step = 24 * dt;
        if (Math.abs(dx) > 0.5 && Math.abs(cat.y - Math.round(cat.y)) < 0.01 && AISLE_Y.indexOf(Math.round(cat.y)) >= 0) {   // along a row aisle first
          cat.x += Math.sign(dx) * Math.min(step, Math.abs(dx)); cat.dir = Math.sign(dx); cat.step += dt;
        } else if (Math.abs(dy) > 0.5) {
          cat.y += Math.sign(dy) * Math.min(step, Math.abs(dy)); cat.step += dt;
        } else if (Math.abs(dx) > 0.5) { cat.x += Math.sign(dx) * Math.min(step, Math.abs(dx)); cat.dir = Math.sign(dx); cat.step += dt; }
        else {
          cat.x = cat.tx; cat.y = cat.ty;
          if (cat.mode === 'toBed') { cat.mode = 'sleep'; cat.until = now + 25 + rnd() * 25; } else { cat.mode = 'sit'; cat.until = now + 2 + rnd() * 4; }
        }
      }
      function px(s, cx, cy, dx, dy, w, h, c) { api.rect(s > 0 ? cx + dx : cx - dx - w, cy + dy, w, h, c); }
      function drawCat(t) {
        const s = cat.dir, cx = Math.round(cat.x), cy = Math.round(cat.y), body = th.blocked, dark = th.floorDark, eye = th.paperInk;
        px(1, cx, cy, -6, -1, 12, 1, th.shadow);
        if (cat.mode === 'sleep') {   // curled up, breathing by one pixel
          const br = !api.reduced() && Math.floor(t * 1.5) % 2 ? 1 : 0;
          api.rect(cx - 5, cy - 4 - br, 10, 4 + br, body); api.rect(cx - 4, cy - 5 - br, 8, 1, body);
          api.rect(cx - 2, cy - 4 - br, 1, 3, dark); api.rect(cx + 1, cy - 4 - br, 1, 3, dark);
          api.rect(cx + 3, cy - 5, 3, 3, body); api.rect(cx + 3, cy - 6, 1, 1, body); api.rect(cx + 5, cy - 6, 1, 1, body); api.rect(cx + 4, cy - 3, 2, 1, th.paper);
          api.rect(cx - 6, cy - 2, 2, 2, dark);
          if (!api.reduced()) { const k = Math.floor(t * 0.8) % 3; api.text('z', cx + 8 + k * 2, cy - 8 - k * 3, th.ink, 5, 'center'); }
          return;
        }
        const walking = cat.mode === 'walk' || cat.mode === 'toBed', leg = walking && Math.floor(cat.step * 6) % 2;
        px(s, cx, cy, -5, -5, 9, 4, body); px(s, cx, cy, -2, -5, 1, 3, dark); px(s, cx, cy, 1, -5, 1, 3, dark);
        px(s, cx, cy, 3, -8, 4, 4, body); px(s, cx, cy, 3, -9, 1, 1, body); px(s, cx, cy, 6, -9, 1, 1, body); px(s, cx, cy, 5, -7, 1, 1, eye);
        px(s, cx, cy, -7, -8, 2, 5, body); px(s, cx, cy, -7, -9, 1, 1, dark);   // the tail, up
        px(s, cx, cy, -4, -1, 1, 1 + (leg ? 1 : 0), body); px(s, cx, cy, -1, -1, 1, 1 + (leg ? 0 : 1), body);
        px(s, cx, cy, 1, -1, 1, 1 + (leg ? 1 : 0), body); px(s, cx, cy, 3, -1, 1, 1 + (leg ? 0 : 1), body);
      }
      api.scene.add({ y: () => cat.y + 1, draw(ctx, t) { if (on && visible) drawCat(t); } });

      /* ------------------------------------------------------------ the loop hooks */
      let lastT = -1;
      function frame(t) {
        if (document.hidden || !visible) { lastT = -1; return; }
        if (!on) { drawOffSign(); return; }
        const now = performance.now() / 1000, dt = lastT < 0 ? 0 : clamp(now - lastT, 0, 0.1); lastT = now;
        moveCat(now, dt);
        drawRoom();
        if (api.reduced()) { for (let i = 0; i < mail.length; i++) mail[i].live = false; } else { demoTick(); flyEnvelopes(t); }
      }
      function drawOffSign() {
        api.rect(rx + 30, ry + 44, 84, 20, th.wallDark); api.text('mail room off', rx + 72, ry + 51, th.muted, 5, 'center'); api.text('Enter: settings', rx + 72, ry + 59, th.muted, 5, 'center');
      }
      M = { frame };
      function demoTick() {
        if (!api.demo.active || !on || api.reduced() || !resumes.length) return;
        const now = performance.now() / 1000;
        if (demoNext === 0) demoNext = now + 3;
        if (now < demoNext) return;
        demoNext = now + 14;
        const r = resumes[0];
        send(deskOf(r.from === '?' ? '' : (jobs.find(j => shortOf(j.id) === r.from) || { id: '' }).id), TRAY, th.accent, 0);
        send(TRAY, deskOf(r.id), th.accent, 2.4);
      };
      if (api.debug(NAME)) window.__krMailroom = { cat, mail, state: () => ({ on, visible, plantLevel, plantAge, resumes: resumes.length, busyDesk, live: mail.filter(m => m.live).length }) };
    },
    drawFront(ctx, t) { if (M) M.frame(t); },
  });
})();
