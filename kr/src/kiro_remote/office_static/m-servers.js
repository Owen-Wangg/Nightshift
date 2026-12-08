// kr-order: 50
'use strict';
// kr office module "servers": the server room. One rack per session that kr recorded (/api/session), with blinking
// lights tied to the session's idle time, an uptime meter against the 8 h session limit (amber from 7 h, red from 8 h),
// the idle time, and the number of running jobs. Click a rack: the camera zooms in and a panel shows the session with
// buttons that COPY the kr stop or kr sessions command. The office never runs anything: it is read-only.
// Data: only api.on('tick') (the session part of each poll) and the jobs of the tick. The ages are counted on from the
// poll with the page's clock, so they move between polls. Jobs are not matched to sessions, so the job count is global.
(function () {
  const ROOM = 'serverroom', NAME = 'servers';
  const LIMIT = 8 * 3600, AMBER_FROM = 7 * 3600;   // the session limit of kr (docs: "started less than 8 hours ago")
  const BUSY_IDLE = 120, WARM_IDLE = 900;           // idle seconds: busy lights, slow lights, then a lone amber light
  const MAX_RACKS = 4, UNITS = 6;
  const RACK_W = 29, RACK_H = 70, GAP = 6, TOP = 17, LEFT = 5;
  const SAFE_ID = /^[A-Za-z0-9._:\/-]{8,200}$/;     // the id goes into a command the user pastes: only plain characters

  function compact(s) {   // 45s, 12m, 1h05
    if (s === null) return '?';
    s = Math.max(0, Math.floor(s));
    if (s < 60) return s + 's';
    if (s < 3600) return Math.floor(s / 60) + 'm';
    return Math.floor(s / 3600) + 'h' + String(Math.floor(s % 3600 / 60)).padStart(2, '0');
  }
  function long(s) {
    if (s === null) return 'unknown';
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return h ? h + ' h ' + m + ' min' : (m ? m + ' min ' + (s % 60) + ' s' : s + ' s');
  }
  const num = v => (typeof v === 'number' && isFinite(v) && v >= 0 ? v : null);

  let impl = null;
  krOffice.register({
    name: NAME,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const PREF = 'servers';
      let on = api.prefs.get(PREF, true) !== false;
      let racks = [], shown = [], overflow = 0, running = 0, stamp = 0, sec = -1, hover = -1, key = '';
      let rackRegions = [], labels = [], toggleRegion = null, runTxt = '0 jobs running', moreTxt = '';
      let demoMade;

      // --- demo fixtures (?demo=1 only): sample racks of the module's own, next to any session demo.js gives
      // (api.demo.want('session') is not called here, so the page's session events stay as the plain demo has them)
      function demoRows(rows) {
        const out = rows.map(r => Object.assign({}, r));
        out.forEach(r => { if (num(r.age_seconds) === null) r.age_seconds = 4320; });
        if (!out.length) out.push({ id: 'demo-rack-current', mode: 'run', current: true, age_seconds: 4320, idle_seconds: 90, probably_alive: true });
        if (!out.some(r => r.id === 'demo-rack-long')) {
          out.push({ id: 'demo-rack-long', mode: 'fan', current: false, age_seconds: 7 * 3600 + 1500, idle_seconds: 600, probably_alive: true });
          out.push({ id: 'demo-rack-over', mode: 'run', current: false, age_seconds: 8 * 3600 + 900, idle_seconds: 3000, probably_alive: true });
          out.push({ id: 'demo-rack-ended', mode: 'exec', current: false, age_seconds: 5400, idle_seconds: 4500, probably_alive: false });
        }
        return out;
      }
      demoMade = api.demo.active === true;

      function parse(session, now) {
        const rows = session && Array.isArray(session.sessions) ? session.sessions.filter(s => s && typeof s.id === 'string') : [];
        const list = (demoMade ? demoRows(rows) : rows).map(s => ({
          id: s.id, mode: typeof s.mode === 'string' ? s.mode.slice(0, 12) : '', current: s.current === true, alive: s.probably_alive === true,
          age0: num(s.age_seconds), idle0: num(s.idle_seconds), started: num(s.started),
          age: null, idle: null, frac: 0, state: 'off', ageTxt: '?', idleTxt: '?', col: th.stale, label: '',
        }));
        list.sort((a, b) => (b.alive ? 1 : 0) - (a.alive ? 1 : 0));   // stable: the server's newest-first order is kept inside each group
        racks = list; shown = list.slice(0, MAX_RACKS); overflow = list.length - shown.length;
        stamp = now; sec = -1;
      }
      function refresh(now) {   // once a second: the numbers and texts (never in the frame itself)
        const dt = (now - stamp) / 1000;
        racks.forEach(r => {
          r.age = r.age0 === null ? null : r.age0 + dt;
          r.idle = r.idle0 === null ? null : r.idle0 + dt;
          r.frac = r.age === null ? 0 : Math.min(1, r.age / LIMIT);
          r.ageTxt = 'up ' + compact(r.age); r.idleTxt = 'idle ' + compact(r.idle);
          if (!r.alive) r.state = 'off';
          else if (r.idle === null) r.state = 'warm';
          else r.state = r.idle <= BUSY_IDLE ? 'busy' : (r.idle <= WARM_IDLE ? 'warm' : 'sleepy');
          r.col = r.age === null || !r.alive ? th.stale : (r.age >= LIMIT ? th.bad : (r.age >= AMBER_FROM ? th.warn : th.good));
          r.over = r.age !== null && r.age >= LIMIT;
          r.near = r.age !== null && r.age >= AMBER_FROM && !r.over;
          r.label = 'Session ' + r.id.slice(0, 12) + ', ' + (r.alive ? 'probably up' : 'probably ended') + ', up ' + long(r.age)
            + (r.over ? ' (over the 8 h limit)' : (r.near ? ' (near the 8 h limit)' : '')) + ', idle ' + long(r.idle) + '. Open details';
        });
        runTxt = running + (running === 1 ? ' job running' : ' jobs running');
        moreTxt = overflow > 0 ? '+' + overflow + ' more' : '';
      }

      // --- regions: one per shown rack, plus the pref switch; rebuilt only when the set of racks changes
      function clearRacks() { rackRegions.forEach(r => r.remove()); rackRegions = []; }
      function rackRect(i) { return { x: room.x + LEFT + i * (RACK_W + GAP), y: room.y + TOP, w: RACK_W, h: RACK_H + 20 }; }
      function build() {
        const k = on ? shown.map(s => s.id).join('|') : '';
        if (k === key && rackRegions.length === (on ? shown.length : 0)) return;
        key = k; clearRacks(); hover = -1; labels = [];
        if (!on) return;
        shown.forEach((s, i) => {
          const rc = rackRect(i);
          rackRegions.push(api.regions.add({ id: 'rack-' + i, x: rc.x, y: rc.y, w: rc.w, h: rc.h, label: 'Session', cursor: 'pointer',
            onHover(h) { hover = h ? i : (hover === i ? -1 : hover); },
            onClick() { openRack(i); } }));
        });
      }
      function syncLabels() {
        if (!on) return;
        rackRegions.forEach((rg, i) => { const s = shown[i]; if (s && labels[i] !== s.label) { labels[i] = s.label; rg.update({ label: s.label }); } });
      }
      function toggleLabel() { return 'Server room display: ' + (on ? 'on. Press to turn it off' : 'off. Press to turn it on'); }
      toggleRegion = api.regions.add({ id: 'toggle', x: room.x + room.w - 31, y: room.y + 3, w: 27, h: 10, label: toggleLabel(), cursor: 'pointer',
        onClick() { api.prefs.set(PREF, !on); } });
      api.on('pref', e => {
        if (e.key !== PREF) return;
        on = api.prefs.get(PREF, true) !== false;
        toggleRegion.update({ label: toggleLabel() }); build();
      });
      api.on('tick', e => {
        const jobs = Array.isArray(e.jobs) ? e.jobs : [];
        running = 0; jobs.forEach(j => { if (j && j.state === 'running') running++; });
        parse(e.session, api.now());
        refresh(api.now()); build(); syncLabels();
      });

      // --- the panel
      let copyNote = null;
      function copyText(text) {
        const ok = () => { if (copyNote) copyNote.textContent = 'copied: ' + text; };
        const fail = () => { if (copyNote) copyNote.textContent = 'could not copy: select the command above'; };
        const fallback = () => {
          const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select();
          let done = false; try { done = document.execCommand('copy'); } catch (err) { done = false; }
          document.body.removeChild(ta); (done ? ok : fail)();
        };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, fallback); else fallback();
      }
      function openRack(i) {
        const s = shown[i]; if (!s) return;
        const rc = room;
        api.camera.zoomTo({ x: rc.x, y: rc.y, w: rc.w, h: rc.h }, 450).then(() => {
          const stop = SAFE_ID.test(s.id) ? 'kr stop --session ' + s.id : null;
          api.panel.open({
            title: 'Session ' + s.id.slice(0, 12),
            onClose() { api.camera.reset(); copyNote = null; },
            build(el) {
              const row = (k, v) => el.appendChild(api.el('div', { className: 'ksv-row' }, [api.el('span', { className: 'ksv-k', text: k }), api.el('span', { className: 'ksv-v', text: v })]));
              row('id', s.id);
              row('state', (s.alive ? 'probably up' : 'probably ended') + (s.current ? ' (the current session)' : ''));
              if (s.mode) row('mode', s.mode);
              if (s.started !== null) row('started', new Date(s.started * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' UTC');
              row('up for', long(s.age) + (s.over ? ' (over the 8 h limit)' : (s.near ? ' (near the 8 h limit)' : '')));
              row('time left', s.age === null ? 'unknown' : (s.over ? 'none: the limit is passed' : long(LIMIT - s.age)));
              row('idle for', long(s.idle));
              row('running jobs', running + ' (all jobs of this office; jobs are not matched to sessions)');
              const bar = api.el('div', { className: 'ksv-meter', role: 'img', 'aria-label': 'Uptime ' + Math.round(s.frac * 100) + ' percent of the 8 hour limit' },
                [api.el('div', { className: 'ksv-fill', style: { width: Math.round(s.frac * 100) + '%', background: s.col } })]);
              el.appendChild(bar);
              el.appendChild(api.el('p', { className: 'ksv-note', text: 'Read-only: these buttons only copy a command. Run it in your terminal.' }));
              const btns = [];
              if (stop) btns.push(api.el('button', { type: 'button', text: 'copy: ' + stop, on: { click: () => copyText(stop) } }));
              btns.push(api.el('button', { type: 'button', text: 'copy: kr sessions', on: { click: () => copyText('kr sessions') } }));
              el.appendChild(api.el('div', { className: 'ksv-btns' }, btns));
              copyNote = api.el('p', { className: 'ksv-note', role: 'status', 'aria-live': 'polite', text: '' });
              el.appendChild(copyNote);
            },
          });
        });
      }
      api.css('.ksv-row{display:flex;gap:10px;padding:2px 0;border-bottom:1px solid ' + th.panelEdge + '}.ksv-k{flex:0 0 96px;color:' + th.muted + '}'
        + '.ksv-v{flex:1;word-break:break-all}.ksv-meter{height:10px;margin:10px 0 6px;background:' + th.wallDark + ';border:1px solid ' + th.panelEdge + '}'
        + '.ksv-fill{height:100%}.ksv-note{color:' + th.muted + ';margin:6px 0;font-size:12px}.ksv-btns{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}');

      // --- drawing
      function visible() {
        if (document.hidden) return false;
        if (api.camera.zoomed()) {   // zoomed on some other room: nothing of this room is on screen
          const c = api.camera.state().rect;
          if (c && (c.x + c.w <= room.x || c.x >= room.x + room.w || c.y + c.h <= room.y || c.y >= room.y + room.h)) return false;
        }
        return true;
      }
      function hash(a, b, c) { return (Math.imul(a * 73856093 ^ b * 19349663 ^ c * 83492791, 2654435761) >>> 0); }
      function drawBadge() {
        const x = room.x + room.w - 31, y = room.y + 3;
        api.rect(x, y, 27, 10, th.wallDark); api.rect(x + 1, y + 1, 25, 8, th.panel);
        api.rect(on ? x + 15 : x + 2, y + 2, 9, 6, on ? th.good : th.stale);
        api.text(on ? 'on' : 'off', on ? x + 8 : x + 19, y + 5.5, th.ink, 5, 'center');
      }
      function drawBehind(ctx, t) {
        api.text('SERVER ROOM', room.x + 6, room.y + 8, th.muted, 5, 'left');
        drawBadge();
        if (!on) { api.text('racks hidden', room.x + room.w / 2, room.y + room.h / 2, th.muted, 5, 'center'); return; }
        if (!visible()) return;
        const now = api.now(), s1 = Math.floor(now / 1000);
        if (s1 !== sec) { sec = s1; refresh(now); syncLabels(); }
        if (!shown.length) api.text('no session recorded', room.x + room.w / 2, room.y + 50, th.muted, 5, 'center');
        for (let i = 0; i < shown.length; i++) {
          const s = shown[i], x = room.x + LEFT + i * (RACK_W + GAP), y = room.y + TOP;
          api.rect(x - 1, y - 1, RACK_W + 2, RACK_H + 2, i === hover ? th.accent : th.wallDark);   // the frame (accent while hovered or focused)
          api.rect(x, y, RACK_W, RACK_H, s.alive ? th.metal : th.panel);
          for (let u = 0; u < UNITS; u++) {
            const uy = y + 4 + u * 10;
            api.rect(x + 3, uy, 17, 8, s.alive ? th.panel : th.wallDark);
            api.rect(x + 11, uy + 2, 7, 1, th.panelEdge); api.rect(x + 11, uy + 5, 7, 1, th.panelEdge);   // the drive slots
          }
          api.rect(x + 22, y + 4, 4, 62, th.wallDark);   // the uptime meter and its 7 h mark
          const h = Math.round(62 * s.frac);
          if (h > 0) api.rect(x + 22, y + 4 + 62 - h, 4, h, s.col);
          api.rect(x + 21, y + 4 + Math.round(62 * (1 - AMBER_FROM / LIMIT)), 6, 1, th.ink);
          api.text(s.ageTxt, x + RACK_W / 2, y + RACK_H + 6, s.over ? th.bad : (s.near ? th.warn : th.ink), 5, 'center');
          api.text(s.idleTxt, x + RACK_W / 2, y + RACK_H + 13, th.muted, 5, 'center');
        }
        api.text(runTxt, room.x + 6, room.y + room.h - 6, running ? th.accent : th.muted, 5, 'left');
        if (moreTxt) api.text(moreTxt, room.x + room.w - 6, room.y + room.h - 6, th.muted, 5, 'right');
      }
      function drawFront(ctx, t) {
        if (api.debug('rooms') && !on) { ctx.save(); ctx.strokeStyle = th.accent; ctx.strokeRect(room.x + 0.5, room.y + 0.5, room.w - 1, room.h - 1); ctx.restore(); }
        if (!on || !shown.length || !visible()) return;
        for (let i = 0; i < shown.length; i++) {
          const s = shown[i]; if (s.state === 'off') continue;
          const x = room.x + LEFT + i * (RACK_W + GAP), y = room.y + TOP;
          // busy: a fast flicker (8 steps a second); warm: slow blinks (1.5 a second); sleepy: one steady amber light
          const rate = s.state === 'busy' ? 8 : 1.5, step = Math.floor(t * rate);
          for (let u = 0; u < UNITS; u++) {
            const uy = y + 4 + u * 10;
            if (s.state === 'sleepy') { if (u === 0) api.rect(x + 5, uy + 3, 2, 2, th.warn); continue; }
            api.rect(x + 5, uy + 3, 2, 2, th.good);   // power: steady
            const lit = s.state === 'busy' ? hash(step, u, i) % 3 !== 0 : hash(step, u, i) % 4 === 0;
            if (lit) api.rect(x + 8, uy + 3, 2, 2, s.state === 'busy' ? th.accent : th.info);
          }
        }
      }
      impl = { behind: drawBehind, front: drawFront };
      build();
    },
    drawBehind(ctx, t) { if (impl) impl.behind(ctx, t); },
    drawFront(ctx, t) { if (impl) impl.front(ctx, t); },
  });
})();
