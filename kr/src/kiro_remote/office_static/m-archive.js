// kr-order: 290
'use strict';
// kr office module "archive": the archive basement room (annex column x 1200..1400, band y 130..260). Jobs that are no longer running
// (finished, failed or stale) are filed as boxes, one box per day, newest day first. A box is as full as its day is busy. A click or
// Enter on a box opens a panel that lists that day's jobs; a job in the list opens in the job panel. The page loads a limited
// number of jobs, so the room says "N of M jobs loaded" and the panel points to "load older jobs". The module only reads the
// loaded jobs; all text reaches the page through api.el (textContent) or the canvas. Nothing runs from here: the buttons open panels.
(function () {
  const ROOM = 'archive', NAME = 'archive';
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const COLS = 7, ROWS = 3, MAX_BOXES = COLS * ROWS;
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  const pad = n => (n < 10 ? '0' : '') + n;

  function dayOf(j) {   // 'YYYY-MM-DD' in local time from started_at, else from the id (jYYYYMMDD-HHMMSS-xxxx); '' when neither says
    const t = Date.parse(j && j.started_at || '');
    if (isFinite(t)) { const d = new Date(t); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()); }
    const m = /^j(\d{4})(\d{2})(\d{2})-/.exec(String(j && j.id || ''));
    return m ? m[1] + '-' + m[2] + '-' + m[3] : '';
  }
  // the boxes: jobs that are not running, grouped by day, newest day first; each box lists its jobs newest first. A pure function.
  function group(jobs) {
    const by = new Map();
    (Array.isArray(jobs) ? jobs : []).forEach(j => {
      if (!j || typeof j.id !== 'string' || j.state === 'running') return;
      const day = dayOf(j); if (!day) return;
      if (!by.has(day)) by.set(day, []);
      by.get(day).push(j);
    });
    return Array.from(by.keys()).sort().reverse().map(day => {
      const list = by.get(day).sort((a, b) => (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
      return { day, jobs: list, failed: list.filter(j => j.state === 'finished' && j.exit_code !== 0).length };
    });
  }
  const dayText = day => { const p = day.split('-'); return MONTHS[Number(p[1]) - 1] + ' ' + Number(p[2]); };
  function status(loaded, total) {   // the note about the limited load
    if (total > loaded) return loaded + ' of ' + total + ' jobs loaded';
    return plural(loaded, 'job', 'jobs') + ' loaded';
  }

  let paint = null;
  krOffice.register({
    name: NAME,
    group, dayOf, status,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const BW = 20, BH = 15, PX = room.x + 9, PY = room.y + 14, PITCH_X = 25, PITCH_Y = 29;
      let boxes = [], regs = [], hover = '', sig = '', loaded = 0, total = 0;

      api.css('.ka-list{list-style:none;margin:0;padding:0;display:grid;gap:6px}.ka-list button{width:100%;text-align:left;display:flex;gap:8px;align-items:baseline;cursor:pointer}'
        + '.ka-list .ka-sum{overflow-wrap:anywhere;flex:1}.ka-note{opacity:.8;font-size:.9em;overflow-wrap:anywhere}');

      const boxPos = i => ({ x: PX + (i % COLS) * PITCH_X, y: PY + Math.floor(i / COLS) * PITCH_Y });
      const stateWord = j => (j.state === 'finished' ? (j.exit_code === 0 ? 'finished' : 'failed') : String(j.state || 'unknown'));
      const totalNow = () => { const t = api.archive && api.archive.total ? Number(api.archive.total()) : 0; return isFinite(t) ? t : 0; };

      function openDay(b) {
        let dialog = null;
        const show = () => api.panel.open({
          title: 'Archive: ' + dayText(b.day) + ' ' + b.day.slice(0, 4), onClose() { api.camera.reset(); },
          build(el) {
            el.appendChild(api.el('p', { text: plural(b.jobs.length, 'job', 'jobs') + ' filed on this day, ' + b.failed + ' failed. Click a job to open it in the job panel.' }));
            const list = api.el('ul', { className: 'ka-list' });
            b.jobs.forEach(j => {
              const btn = api.el('button', { type: 'button', 'aria-label': 'Open job ' + j.id + ', ' + stateWord(j),
                on: { click() { if (dialog) dialog.close(); api.openJob(j.id); } } },
                [api.el('strong', { text: String(j.short || j.id) }), api.el('span', { text: stateWord(j) }), api.el('span', { className: 'ka-sum', text: String(j.summary || '').slice(0, 160) })]);
              list.appendChild(api.el('li', {}, [btn]));
            });
            el.appendChild(list);
            el.appendChild(api.el('p', { className: 'ka-note', text: status(loaded, total) + '. Older jobs are not here until "load older jobs" has fetched them.' }));
          },
        });
        const z = api.camera.zoomTo({ x: room.x, y: room.y, w: room.w, h: room.h }, 400);
        const open = () => { dialog = show(); };
        if (z && typeof z.then === 'function') z.then(open); else open();
      }

      function rebuild() {
        const jobs = api.jobs();
        const all = group(jobs);
        loaded = jobs.length; total = totalNow();
        const s = all.map(b => b.day + ':' + b.jobs.length + ':' + b.failed).join('|') + '/' + loaded + '/' + total;
        if (s === sig) return;
        sig = s; boxes = all.slice(0, MAX_BOXES); boxes.more = all.length - boxes.length;
        regs.forEach(r => r.remove()); regs = [];
        boxes.forEach((b, i) => {
          const p = boxPos(i);
          regs.push(api.regions.add({ id: 'box-' + b.day, x: p.x, y: p.y, w: BW, h: BH + 8, z: 1, cursor: 'pointer',
            label: 'Archive box ' + dayText(b.day) + ': ' + plural(b.jobs.length, 'job', 'jobs') + (b.failed ? ', ' + b.failed + ' failed' : '') + '. List them',
            onClick() { openDay(b); }, onHover: h => { hover = h ? b.day : (hover === b.day ? '' : hover); } }));
        });
      }
      api.on('tick', rebuild);
      rebuild();

      paint = function () {
        const x0 = room.x, y0 = room.y, w = room.w;
        api.rect(x0, y0, w, 11, th.panel);
        api.text('ARCHIVE', x0 + 5, y0 + 6, th.accent, 5, 'left');
        api.text(status(loaded, total), x0 + w - 5, y0 + 6, total > loaded ? th.warn : th.muted, 4.5, 'right');
        for (let r = 0; r < ROWS; r++) {   // the shelves
          const sy = PY + r * PITCH_Y + BH + 1;
          api.rect(x0 + 3, sy, w - 6, 2, th.floorDark); api.rect(x0 + 3, sy + 2, w - 6, 1, th.shadow);
        }
        if (!boxes.length) api.text('no filed jobs yet', x0 + w / 2, y0 + room.h / 2, th.muted, 5, 'center');
        const peak = Math.max(1, ...boxes.map(b => b.jobs.length));
        boxes.forEach((b, i) => {
          const p = boxPos(i), hot = hover === b.day;
          api.rect(p.x, p.y, BW, BH, hot ? th.accent : th.floorDark);
          api.rect(p.x + 1, p.y + 1, BW - 2, BH - 2, th.paper);
          const fill = Math.max(2, Math.round((BH - 4) * b.jobs.length / peak));   // as full as the day is busy
          api.rect(p.x + 2, p.y + BH - 2 - fill, BW - 4, fill, b.failed ? th.bad : th.good);
          api.rect(p.x + 6, p.y + 1, BW - 12, 2, th.metal);   // the handle slot
          api.rect(p.x + 4, p.y + 5, BW - 8, 8, th.paper);   // a label plate keeps the day number readable on the fill
          api.text(String(Number(b.day.slice(8))), p.x + BW / 2, p.y + 9.5, th.paperInk, 6, 'center');
          api.text(MONTHS[Number(b.day.slice(5, 7)) - 1], p.x + BW / 2, p.y + BH + 5, th.muted, 4, 'center');
        });
        if (boxes.more > 0) api.text('+' + plural(boxes.more, 'older day', 'older days'), room.x + w - 5, room.y + room.h - 5, th.muted, 4.5, 'right');
      };
    },
    drawBehind(ctx, t, api) { if (paint) paint(); },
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
