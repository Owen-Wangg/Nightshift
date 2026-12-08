'use strict';
// kr office module "wall": the empty wall room of the annex (top right) gets a pixel-art wall clock with the local time,
// a wall calendar with the date and a small framed banner with the number of jobs that run, finished today and failed
// today. The counts come from the jobs the page has loaded only (the banner and the panel say so). A click or Enter on
// any of them zooms in and opens a small panel. Day and night follow the ambience module's time of day (its
// "ambience-time" preference, else the clock): by night the clock face is dark with glowing hands and the banner lamp is on.
// Under reduced motion the second hand stands still at 12. `#still=1` freezes the clock at Tue 8 Dec 2026, 10:08:30 for
// pictures and tests. Job data is only read; all text reaches the page through api.el (textContent).
(function () {
  const ROOM = 'wall', NAME = 'wall', PREF = 'wall';
  const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
  const MONTH_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const FIXED_HOUR = { day: 12, evening: 18.6, night: 23 };
  const pad = n => (n < 10 ? '0' : '') + n;
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  const dayKey = ms => { const d = new Date(ms); return d.getFullYear() * 400 + d.getMonth() * 32 + d.getDate(); };

  // the counts: a pure function of the loaded jobs, so it can be tested alone
  function count(jobs, now, demo) {
    const when = j => {   // the end of a finished job in ms: result.ended_at (epoch seconds), else started_at plus elapsed
      const res = j.result, e = res && typeof res.ended_at === 'number' ? res.ended_at * 1000 : NaN;
      if (isFinite(e)) return e;
      const s = Date.parse(j.started_at || '');
      return isFinite(s) ? s + (typeof j.elapsed === 'number' && j.elapsed >= 0 ? j.elapsed * 1000 : 0) : NaN;
    };
    let ref = now;   // the demo data is dated in the past: there "today" is the day of its newest job
    if (demo) jobs.forEach(j => { const s = when(j); if (isFinite(s) && (ref === now || s > ref)) ref = s; });
    const day = dayKey(ref), out = { running: 0, finished: 0, failed: 0, loaded: jobs.length };
    jobs.forEach(j => {
      if (!j) return;
      if (j.state === 'running') out.running++;
      else if (j.state === 'finished') {
        const w = when(j);
        if (!isFinite(w) || dayKey(w) !== day) return;
        if (j.exit_code === 0) out.finished++; else out.failed++;
      }
    });
    return out;
  }

  let paint = null, visibleNow = null;   // set by init
  krOffice.register({
    name: NAME,
    count,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const still = api.flag('still') === '1';
      const CX = room.x + 74, CY = room.y + 41, R = 30;
      const CAL = { x: room.x + 158, y: room.y + 10, w: 82, h: 64 };
      const BAN = { x: room.x + 262, y: room.y + 18, w: 112, h: 44 };
      const TOG = { x: room.x + room.w - 12, y: room.y + 3, w: 9, h: 9 };
      let on = api.prefs.get(PREF, true) !== false, hover = '', counts = count(api.jobs(), api.now(), api.demo.active);
      let regs = [], visible = true, minuteKey = -1;

      api.css('.kw-list{list-style:none;margin:0;padding:0;display:grid;gap:6px}.kw-list li{border:1px solid ' + th.panelEdge + ';border-radius:3px;padding:6px 8px;display:flex;justify-content:space-between;gap:8px}'
        + '.kw-big{font-size:1.4em;font-weight:bold}.kw-note{opacity:.8;font-size:.9em;overflow-wrap:anywhere}');

      const clockDate = () => (still ? new Date(2026, 11, 8, 10, 8, 30) : new Date(api.now()));
      function isNight(d) {   // the ambience module's time of day when it is fixed, else the hour of the clock
        const t = api.prefs.get('ambience-time', 'clock');
        const h = FIXED_HOUR[t] !== undefined ? FIXED_HOUR[t] : d.getHours() + d.getMinutes() / 60;
        return h >= 19.5 || h < 6;
      }
      const timeText = d => pad(d.getHours()) + ':' + pad(d.getMinutes());
      const dateText = d => DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + MONTH_LONG[d.getMonth()] + ' ' + d.getFullYear();
      const bannerText = () => plural(counts.running, 'job runs', 'jobs run') + ', ' + counts.finished + ' finished today, ' + counts.failed + ' failed today (loaded jobs only)';

      function labels() {
        const d = clockDate();
        regs.forEach(r => {
          if (r.id === 'clock') r.update({ label: 'Wall clock: ' + timeText(d) + '. Open the wall panel' });
          else if (r.id === 'calendar') r.update({ label: 'Wall calendar: ' + dateText(d) + '. Open the wall panel' });
          else if (r.id === 'banner') r.update({ label: 'Job banner: ' + bannerText() + '. Open the wall panel' });
        });
      }
      function place() {
        regs.forEach(r => r.remove()); regs = [];
        regs.push(api.regions.add({ id: 'toggle', x: TOG.x, y: TOG.y, w: TOG.w, h: TOG.h, z: 3, cursor: 'pointer',
          label: on ? 'Hide the wall clock, calendar and job banner' : 'Show the wall clock, calendar and job banner', onClick() { api.prefs.set(PREF, !on); } }));
        if (on) {
          const mk = (id, box, name) => regs.push(api.regions.add({ id, x: box.x, y: box.y, w: box.w, h: box.h, z: 1, cursor: 'pointer', label: name,
            onClick: openWall, onHover: h => { hover = h ? id : (hover === id ? '' : hover); } }));
          mk('clock', { x: CX - R - 2, y: CY - R - 2, w: 2 * R + 4, h: 2 * R + 14 }, 'Wall clock');
          mk('calendar', CAL, 'Wall calendar');
          mk('banner', BAN, 'Job banner');
        }
        minuteKey = -1; labels();
      }

      function openWall() {
        const show = () => api.panel.open({
          title: 'Office wall', onClose() { api.camera.reset(); },
          build(el) {
            const d = clockDate();
            el.appendChild(api.el('p', { className: 'kw-big', text: timeText(d) }));
            el.appendChild(api.el('p', { text: dateText(d) + (still ? ' (frozen by #still=1)' : '') }));
            const rows = [['Running now', counts.running], ['Finished today', counts.finished], ['Failed today', counts.failed]];
            el.appendChild(api.el('ul', { className: 'kw-list' }, rows.map(r => api.el('li', {}, [api.el('span', { text: r[0] }), api.el('strong', { text: String(r[1]) })]))));
            el.appendChild(api.el('p', { className: 'kw-note', text: 'These numbers count the ' + plural(counts.loaded, 'job', 'jobs') + ' loaded in this window only'
              + (api.demo.active ? ' ("today" is the day of the newest demo job)' : '') + '. Older jobs count once "load older jobs" has fetched them. Finished means exit code 0; failed means another exit code.' }));
          },
        });
        const z = api.camera.zoomTo({ x: room.x, y: room.y, w: room.w, h: room.h }, 400);
        if (z && typeof z.then === 'function') z.then(show); else show();
      }

      function refresh() {
        const c = count(api.jobs(), api.now(), api.demo.active);
        const same = c.running === counts.running && c.finished === counts.finished && c.failed === counts.failed && c.loaded === counts.loaded;
        counts = c;
        if (!same) labels();
      }
      api.on('tick', refresh);
      api.on('pref', e => { if (e.key === PREF) { const v = e.value !== false; if (v !== on) { on = v; place(); } } });
      const cv = document.getElementById('cv');
      if (cv && typeof IntersectionObserver === 'function') new IntersectionObserver(es => { es.forEach(en => { visible = en.isIntersecting; }); }).observe(cv);
      place();

      // ---- drawing
      function disc(cx, cy, r, c) { for (let dy = -r; dy <= r; dy++) { const hw = Math.round(Math.sqrt(r * r - dy * dy)); api.rect(cx - hw, cy + dy, 2 * hw + 1, 1, c); } }
      function hand(deg, len, c, w) {   // a line from the clock centre, 0 degrees is 12 o'clock
        const a = deg * Math.PI / 180, sx = Math.sin(a), sy = -Math.cos(a);
        for (let i = 0; i <= len; i++) api.rect(Math.round(CX + sx * i - (w - 1) / 2), Math.round(CY + sy * i - (w - 1) / 2), w, w, c);
      }
      function drawClock(d, night) {
        disc(CX, CY + 1, R, th.shadow);
        disc(CX, CY, R, night ? th.metal : th.floorDark);
        disc(CX, CY, R - 3, night ? th.panel : th.paper);
        const ink = night ? th.accent : th.paperInk;
        for (let i = 0; i < 12; i++) {
          const a = i * Math.PI / 6, big = i % 3 === 0, r0 = R - 5, x = Math.round(CX + Math.sin(a) * r0), y = Math.round(CY - Math.cos(a) * r0);
          api.rect(x - (big ? 1 : 0), y - (big ? 1 : 0), big ? 3 : 2, big ? 3 : 2, ink);
        }
        const s = d.getSeconds(), m = d.getMinutes() + s / 60, h = (d.getHours() % 12) + m / 60;
        hand(h * 30, 12, ink, 2);
        hand(m * 6, 19, ink, 1);
        hand(api.reduced() || still ? 0 : s * 6, 22, th.bad, 1);   // the second hand stands still at 12 under reduced motion and in still mode
        api.rect(CX - 1, CY - 1, 3, 3, th.bad);
        api.text(timeText(d), CX, CY + R + 8, night ? th.accent : th.ink, 5, 'center');
      }
      function drawCalendar(d, night) {
        const x = CAL.x, y = CAL.y, w = CAL.w, h = CAL.h;
        api.rect(x + 2, y + 2, w, h, th.shadow);
        api.rect(x, y, w, h, night ? th.ink : th.paper);
        api.rect(x, y, w, 15, th.bad);
        api.rect(x + 10, y - 3, 3, 5, th.metal); api.rect(x + w - 13, y - 3, 3, 5, th.metal);   // the rings
        api.text(MONTHS[d.getMonth()] + ' ' + d.getFullYear(), x + w / 2, y + 8, th.paper, 5, 'center');
        api.text(String(d.getDate()), x + w / 2, y + 36, th.paperInk, 22, 'center');
        api.text(DAYS[d.getDay()].toUpperCase(), x + w / 2, y + h - 7, th.paperInk, 5, 'center');
        if (hover === 'calendar') api.rect(x, y + h, w, 1, th.accent);
      }
      function drawBanner(night) {
        const x = BAN.x, y = BAN.y, w = BAN.w, h = BAN.h;
        api.rect(x - 2, y - 2, w + 4, h + 4, hover === 'banner' ? th.accent : th.floorDark);   // frame
        api.rect(x, y, w, h, th.panel);
        api.rect(x + w / 2 - 1, y - 6, 3, 4, th.metal);   // the hook
        api.text('JOBS TODAY', x + w / 2, y + 6, th.accent, 5, 'center');
        const rows = [['running', counts.running, th.info], ['finished', counts.finished, th.good], ['failed', counts.failed, th.bad]];
        rows.forEach((r, i) => {
          const yy = y + 16 + i * 9;
          api.rect(x + 6, yy - 2, 4, 4, r[2]);
          api.text(r[0], x + 14, yy, th.ink, 5, 'left');
          api.text(String(r[1] > 999 ? '999+' : r[1]), x + w - 6, yy, th.paper, 5, 'right');
        });
        if (night) { api.rect(x + w / 2 - 12, y - 8, 24, 1, th.accent); api.rect(x + w / 2 - 8, y - 7, 16, 1, th.warn); }   // the picture lamp
        if (hover === 'banner' || hover === 'clock' || hover === 'calendar') api.text('loaded jobs only', x + w / 2, y + h + 8, th.accent, 5, 'center');
      }

      paint = function () {
        const night = isNight(clockDate()), d = clockDate();
        api.rect(room.x, room.y + 78, room.w, 14, th.wallDark);   // the wainscot
        api.rect(room.x, room.y + 77, room.w, 1, th.floorDark);
        if (!on) { api.text('wall hidden', room.x + room.w / 2, room.y + room.h / 2, th.muted, 5, 'center'); }
        else { drawClock(d, night); drawCalendar(d, night); drawBanner(night); }
        api.rect(TOG.x, TOG.y, 9, 9, th.panelEdge); api.rect(TOG.x + 1, TOG.y + 1, 7, 7, th.panel);
        api.rect(TOG.x + 3, TOG.y + 4, 3, 1, th.ink); if (!on) api.rect(TOG.x + 4, TOG.y + 3, 1, 3, th.ink);
        if (d.getMinutes() !== minuteKey) { minuteKey = d.getMinutes(); labels(); }
      };
      visibleNow = () => visible && !document.hidden;
    },
    drawBehind(ctx, t, api) {
      if (paint && visibleNow()) paint();
    },
    drawFront(ctx, t, api) {
      if (api.debug('rooms')) {
        const r = api.rooms.get(ROOM);
        ctx.save();
        ctx.globalAlpha = 0.5; ctx.strokeStyle = api.theme.accent; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        ctx.strokeRect(r.x + 0.5, r.y + 0.5, r.w - 1, r.h - 1);
        ctx.restore();
        api.text(ROOM + ' (' + NAME + ')', r.x + 4, r.y + 7, api.theme.accent, 5, 'left');
      }
    },
  });
})();
