// kr-order: 210
'use strict';
// kr office module "fame": the hall of fame, the top room of the second annex column (x 1200..1400, y 0..130).
// Five trophies stand for the records of the jobs the page has loaded: the fastest successful job, the longest successful
// run, the biggest diff, the longest streak without a failure and the most jobs started in one day. A click on a trophy
// zooms in and opens a panel that lists each record with its job. The break room (m-lounge.js) keeps its own small shelf
// of four records; its panel links here. Records are computed from the loaded jobs only. Job text is untrusted: it only
// reaches the page through api.el (textContent) and canvas text.
(function () {
  const ROOM = 'fame', SLOTS = 5;
  let api = null, room = null, hasRoom = false, regions = [], observer = null;
  const state = { records: [], loaded: 0, visible: true };

  /* ---- records: pure functions of the job list */
  const fin = j => j && j.state === 'finished';
  const ok = j => fin(j) && j.exit_code === 0;
  const num = v => (typeof v === 'number' && isFinite(v) ? v : 0);
  function fmtTime(s) {
    s = Math.round(s);
    if (s < 60) return s + 's';
    if (s < 3600) return Math.floor(s / 60) + 'm' + (s % 60 ? String(s % 60).padStart(2, '0') + 's' : '');
    return Math.floor(s / 3600) + 'h' + String(Math.floor((s % 3600) / 60)).padStart(2, '0') + 'm';
  }
  function byTime(a, b) {
    const x = String(a.started_at || ''), y = String(b.started_at || '');
    return x < y ? -1 : x > y ? 1 : (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
  }
  function diffSize(j) {
    const d = j && j.result && j.result.diff;
    return d && typeof d === 'object' ? num(d.added) + num(d.deleted) : 0;
  }
  function dayOf(j) {   // the local calendar day a job started on, or null
    const ms = Date.parse(j.started_at || '');
    if (!isFinite(ms)) return null;
    const d = new Date(ms);
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  function computeRecords(jobs) {
    const list = jobs.slice().sort(byTime);
    let fast = null, long = null, big = null, run = 0, best = 0, bestEnd = null;
    const days = new Map(), dayJobs = new Map();
    list.forEach(j => {
      if (ok(j) && num(j.elapsed) > 0) {
        if (!fast || j.elapsed < fast.elapsed) fast = j;
        if (!long || j.elapsed > long.elapsed) long = j;
      }
      if (fin(j) && diffSize(j) > 0 && (!big || diffSize(j) > diffSize(big))) big = j;
      if (fin(j)) { run = ok(j) ? run + 1 : 0; if (run > 0 && run >= best) { best = run; bestEnd = j; } }
      const d = dayOf(j);
      if (d) { days.set(d, (days.get(d) || 0) + 1); dayJobs.set(d, j); }
    });
    let topDay = null, topN = 0;
    days.forEach((n, d) => { if (n > topN || (n === topN && d > topDay)) { topDay = d; topN = n; } });
    const none = 'no record yet', approx = j => (j && j.elapsed_approx ? ' (approximate)' : '');
    return [
      { key: 'fast', title: 'Fastest successful job', short: 'FASTEST', col: 'info', job: fast, value: fast ? fmtTime(fast.elapsed) : '-',
        detail: fast ? 'finished clean in ' + fmtTime(fast.elapsed) + approx(fast) : none },
      { key: 'long', title: 'Longest successful run', short: 'LONGEST', col: 'good', job: long, value: long ? fmtTime(long.elapsed) : '-',
        detail: long ? 'ran for ' + fmtTime(long.elapsed) + ' and finished clean' + approx(long) : none },
      { key: 'diff', title: 'Biggest diff', short: 'DIFF', col: 'warn', job: big, value: big ? '+' + diffSize(big) : '-',
        detail: big ? diffSize(big) + ' lines changed (+' + num(big.result.diff.added) + ' -' + num(big.result.diff.deleted) + ')' : none },
      { key: 'streak', title: 'Longest streak without a failure', short: 'STREAK', col: 'blocked', job: bestEnd, value: best ? 'x' + best : '-',
        detail: best ? best + ' clean jobs in a row, ending with this one' : none },
      { key: 'day', title: 'Most jobs in a day', short: 'BUSIEST', col: 'accent', job: topDay ? dayJobs.get(topDay) : null, value: topN ? String(topN) : '-',
        detail: topN ? topN + ' job' + (topN === 1 ? '' : 's') + ' started on ' + topDay + ' (the latest of them is shown)' : none },
    ];
  }
  function recompute(jobs) { state.loaded = jobs.length; state.records = computeRecords(jobs); }

  /* ---- drawing */
  function cup(x, y, tint, shine, base) {   // a 14 x 14 trophy
    api.rect(x + 1, y, 12, 5, tint); api.rect(x + 3, y + 5, 8, 2, tint); api.rect(x + 6, y + 7, 2, 3, tint);
    api.rect(x - 1, y + 1, 2, 3, tint); api.rect(x + 13, y + 1, 2, 3, tint);   // handles
    api.rect(x + 3, y + 10, 8, 3, base); api.rect(x + 2, y + 13, 10, 1, base);
    if (shine) api.rect(x + 3, y + 1, 2, 3, shine);
  }
  function cellOf(i) { return { x: room.x + 4 + (i % 3) * 60, y: room.y + 24 + (i > 2 ? 1 : 0) * 38 }; }
  function drawRoom(ctx, t) {
    const th = api.theme, x0 = room.x, y0 = room.y;
    api.rect(x0, y0, room.w, 20, th.wall); api.rect(x0, y0 + 20, room.w, 2, th.wallDark);   // back wall
    api.text('HALL OF FAME', x0 + room.w / 2, y0 + 7, th.accent, 5, 'center');
    api.rect(x0 + 4, y0 + 4, 3, 12, th.carpet); api.rect(x0 + room.w - 7, y0 + 4, 3, 12, th.carpet);   // banners
    api.rect(x0 + 6, y0 + 106, room.w - 12, 6, th.carpet); api.rect(x0 + 6, y0 + 106, room.w - 12, 1, th.accent);   // red carpet
    const blink = !api.reduced() && Math.floor(t * 2) % 2 === 0;
    for (let i = 0; i < SLOTS; i++) {
      const r = state.records[i]; if (!r) continue;
      const c = cellOf(i), earned = !!r.job, mid = c.x + 28;
      api.rect(c.x + 2, c.y + 14, 52, 24, th.panel); api.rect(c.x + 2, c.y + 14, 52, 1, th.panelEdge);   // the plinth
      cup(mid - 7, c.y, earned ? th.accent : th.stale, earned ? th.paper : null, earned ? th[r.col] : th.stale);
      if (earned && blink) api.rect(mid + 8, c.y - 1, 1, 1, th.paper);
      api.text(r.value, mid, c.y + 22, earned ? th.paper : th.muted, 5, 'center');
      api.text(r.short, mid, c.y + 31, th.muted, 5, 'center');
    }
    const c5 = cellOf(5);   // the sixth cell: a plaque with the number of loaded jobs
    api.rect(c5.x + 2, c5.y + 6, 52, 24, th.wallDark);
    api.text(state.loaded + ' JOBS', c5.x + 28, c5.y + 11, th.muted, 5, 'center');
    api.text('LOADED', c5.x + 28, c5.y + 21, th.muted, 5, 'center');
  }

  /* ---- panel */
  function openPanel() {
    const show = () => api.panel.open({ title: 'Hall of fame', onClose() { api.camera.reset(); }, build(el) { buildPanel(el); } });
    const z = api.camera.zoomTo({ x: room.x, y: room.y, w: room.w, h: room.h }, 400);
    if (z && typeof z.then === 'function') z.then(show); else show();
  }
  function buildPanel(el) {
    const mk = (tag, props, kids) => api.el(tag, props, kids);
    const list = mk('ul', { className: 'krf-list' });
    state.records.forEach(r => {
      const j = r.job;
      const kids = [mk('div', { className: 'krf-head' }, [mk('strong', { text: r.title }), mk('span', { className: 'krf-val', text: r.value })])];
      if (j) {
        kids.push(mk('div', { className: 'krf-job', text: (j.short || j.id) + ' - ' + String(j.summary || '').slice(0, 120) }));
        kids.push(mk('div', { className: 'krf-note', text: r.detail + (j.repo ? ' - ' + j.repo : '') }));
        kids.push(mk('button', { type: 'button', text: 'open job ' + (j.short || ''), 'aria-label': 'Open job ' + (j.short || j.id) + ' (' + r.title + ')',
          on: { click() { const id = j.id; api.panel.close(); api.openJob(id); } } }));
      } else kids.push(mk('div', { className: 'krf-note', text: r.detail }));
      list.appendChild(mk('li', {}, kids));
    });
    el.appendChild(list);
    el.appendChild(mk('p', { className: 'krf-note', text: 'Records come from the ' + state.loaded + ' jobs loaded in this window only; older jobs count once loaded. ' +
      'Speed and run time need a clean finish (exit code 0). The break room shelf shows a shorter list of records.' }));
  }

  function place() {
    regions.forEach(r => r.remove()); regions = [];
    state.records.forEach((r, i) => {
      const c = cellOf(i);
      regions.push(api.regions.add({ id: 'trophy-' + r.key, x: c.x + 2, y: c.y - 1, w: 52, h: 38, cursor: 'pointer',
        label: 'Trophy: ' + r.title + (r.job ? ', ' + r.value : ', no record yet') + '. Opens the hall of fame list', onClick: openPanel }));
    });
  }

  krOffice.register({
    name: 'fame',
    init(a) {
      api = a; room = api.rooms.get(ROOM); hasRoom = true;
      api.css('.krf-list{list-style:none;margin:0;padding:0;display:grid;gap:10px}.krf-list li{border:1px solid #3d3247;padding:8px;display:grid;gap:4px}' +
        '.krf-head{display:flex;justify-content:space-between;gap:8px}.krf-val{font-weight:bold}.krf-job{overflow-wrap:anywhere}.krf-note{opacity:.8;font-size:.9em;overflow-wrap:anywhere}');
      recompute(api.jobs()); place();
      api.on('tick', e => { if (e.changed) recompute(e.jobs); });
      const cv = typeof document !== 'undefined' && document.getElementById('cv');
      if (cv && typeof IntersectionObserver === 'function') {
        observer = new IntersectionObserver(es => { es.forEach(en => { state.visible = en.isIntersecting; }); });
        observer.observe(cv);
      }
    },
    drawBehind(ctx, t) {
      if (!hasRoom || (typeof document !== 'undefined' && document.hidden) || !state.visible) return;
      drawRoom(ctx, t);
      if (api.debug('rooms')) { api.rect(room.x, room.y, room.w, 1, api.theme.accent); api.rect(room.x, room.y + room.h - 1, room.w, 1, api.theme.accent); }
    },
  });
})();
