// kr-order: 70
'use strict';
// kr office module "lounge": the break room and the trophy shelf.
// Finished and stale jobs rest in the break room (at most six figures, newest first), a coffee counter counts the jobs
// that finished today, and a shelf holds four records of the jobs the page has loaded: the fastest job, the longest
// green streak, the biggest diff and the most guard blocks survived. A click on the shelf zooms in and lists each
// record with the job that holds it. Everything is computed from the loaded jobs only (never from older ones).
// All job text is untrusted: it only ever reaches the page through api.el (textContent).
(function () {
  const ROOM = 'lounge', PREF = 'lounge', MAX_FIGURES = 6, MAX_CUPS = 8;
  let api = null, room = null, hasRoom = false;
  const state = { on: true, visible: true, figures: [], coffee: 0, coffeeLabel: 'COFFEE 0 TODAY', cups: 0, records: [], loaded: 0 };
  let shelfRegion = null, counterRegion = null, toggleRegion = null, observer = null;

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
  function computeRecords(jobs) {
    const done = jobs.filter(fin).sort(byTime);
    let fast = null, big = null, safe = null, run = 0, best = 0, bestEnd = null, bestLen = 0;
    done.forEach(j => {
      if (ok(j) && num(j.elapsed) > 0 && (!fast || j.elapsed < fast.elapsed)) fast = j;
      if (diffSize(j) > 0 && (!big || diffSize(j) > diffSize(big))) big = j;
      if (ok(j) && num(j.blocked) > 0 && (!safe || j.blocked > safe.blocked)) safe = j;
      run = ok(j) ? run + 1 : 0;
      if (run > 0 && run >= best) { best = run; bestEnd = j; bestLen = run; }
    });
    const none = 'no record yet';
    return [
      { key: 'fast', title: 'Fastest job', short: 'FAST', col: 'info', job: fast, value: fast ? fmtTime(fast.elapsed) : '-',
        detail: fast ? 'finished clean in ' + fmtTime(fast.elapsed) + (fast.elapsed_approx ? ' (approximate)' : '') : none },
      { key: 'streak', title: 'Longest green streak', short: 'STREAK', col: 'good', job: bestEnd, value: best ? 'x' + bestLen : '-',
        detail: best ? bestLen + ' clean jobs in a row, ending with this one' : none },
      { key: 'diff', title: 'Biggest diff', short: 'DIFF', col: 'warn', job: big, value: big ? '+' + diffSize(big) : '-',
        detail: big ? diffSize(big) + ' lines changed (+' + num(big.result.diff.added) + ' -' + num(big.result.diff.deleted) + ')' : none },
      { key: 'guard', title: 'Most guard blocks survived', short: 'GUARD', col: 'blocked', job: safe, value: safe ? String(safe.blocked) : '-',
        detail: safe ? 'finished clean after ' + safe.blocked + ' guard block' + (safe.blocked === 1 ? '' : 's') : none },
    ];
  }
  function dayKey(ms) { const d = new Date(ms); return d.getFullYear() * 400 + d.getMonth() * 32 + d.getDate(); }
  function recompute(jobs, now) {
    const stamp = j => Date.parse(j.started_at || '');
    // the demo data is dated in the past: there "today" is the day of its newest job
    let ref = now;
    if (api.demo.active) jobs.forEach(j => { const s = stamp(j); if (isFinite(s) && (ref === now || s > ref)) ref = s; });
    const day = dayKey(ref);
    state.coffee = jobs.filter(j => fin(j) && isFinite(stamp(j)) && dayKey(stamp(j)) === day).length;
    state.coffeeLabel = 'COFFEE ' + (state.coffee > 99 ? '99+' : state.coffee) + ' TODAY';
    if (counterRegion) counterRegion.update({ label: 'Coffee counter: ' + state.coffee + ' jobs finished today' });
    state.cups = Math.min(MAX_CUPS, state.coffee);
    state.loaded = jobs.length;
    state.records = computeRecords(jobs);
    const rest = jobs.filter(j => fin(j) || j.state === 'stale').sort(byTime).reverse().slice(0, MAX_FIGURES);
    state.figures = rest.map((j, i) => ({ role: api.theme.roles[j.role] ? j.role : 'dev', mood: j.state === 'stale' ? 'stale' : (j.exit_code === 0 ? 'good' : 'bad'), i }));
  }

  /* ---- sprites, compiled once into flat runs so a frame allocates nothing */
  function compile(rows, pal) {
    const runs = [], cols = [];
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const c = row[x];
        if (c === '.') { x++; continue; }
        let n = 1; while (x + n < row.length && row[x + n] === c) n++;
        runs.push(x, y, n); cols.push(pal[c]); x += n;
      }
    });
    return { runs, cols };
  }
  function blit(s, x, y) {
    for (let i = 0, k = 0; k < s.cols.length; i += 3, k++) api.rect(x + s.runs[i], y + s.runs[i + 1], s.runs[i + 2], 1, s.cols[k]);
  }
  let MACHINE = null, MUG = null;
  function build() {
    const th = api.theme;
    MACHINE = compile(['.mmmmmmm.', '.mddddmm.', '.mdbbdmm.', '.mddddmm.', '.mmmmmmm.', '.mm..mmm.', '.mm..mmm.', '.mmmmmmm.'], { m: th.metal, d: th.panel, b: th.bad });
    MUG = compile(['mmm.', 'mmmm', 'mmm.'], { m: th.paper });
  }

  /* ---- drawing */
  function figure(x, y, f, sitting) {
    const th = api.theme;
    api.rect(x - 1, y, 4, 4, th.accent); api.rect(x - 2, y + 4, 6, 6, th.roles[f.role] || th.info);
    if (!sitting) { api.rect(x - 1, y + 10, 2, 3, th.metal); api.rect(x + 1, y + 10, 2, 3, th.metal); }
    api.rect(x - 1, y + 1, 1, 1, th.panel); api.rect(x + 1, y + 1, 1, 1, th.panel);   // eyes
    api.rect(x + 3, y - 3, 3, 3, th[f.mood]);   // the outcome: green clean, red failed, grey stale
  }
  function drawRoom(ctx, t) {
    const th = api.theme, x0 = room.x, y0 = room.y;
    // back wall with a window and the room's sign
    api.rect(x0, y0, room.w, 34, th.wall); api.rect(x0, y0 + 34, room.w, 2, th.wallDark);
    api.rect(x0 + 100, y0 + 6, 28, 20, th.wallDark); api.rect(x0 + 102, y0 + 8, 24, 16, th.glass);
    api.rect(x0 + 113, y0 + 8, 1, 16, th.wallDark); api.rect(x0 + 102, y0 + 15, 24, 1, th.wallDark);
    api.text('BREAK ROOM', x0 + 6, y0 + 7, th.accent, 5, 'left');
    // rug
    api.rect(x0 + 8, y0 + 64, 124, 48, th.panelEdge); api.rect(x0 + 10, y0 + 66, 120, 44, th.panel);
    // coffee counter
    api.rect(x0 + 6, y0 + 36, 82, 22, th.floorDark); api.rect(x0 + 6, y0 + 36, 82, 3, th.floor);
    blit(MACHINE, x0 + 10, y0 + 29);
    const steamOn = !api.reduced(), ph = Math.floor(t * 4) % 4;
    if (steamOn) { api.rect(x0 + 14 + (ph % 2), y0 + 24 - ph, 1, 2, th.paper); api.rect(x0 + 16 - (ph % 2), y0 + 22 - ph, 1, 2, th.muted); }
    for (let i = 0; i < state.cups; i++) blit(MUG, x0 + 24 + i * 7, y0 + 33);
    api.rect(x0 + 6, y0 + 58, 82, 2, th.shadow);
    api.text(state.coffeeLabel, x0 + 8, y0 + 48, th.paper, 5, 'left');
    // sofa and the resting figures
    const sx = x0 + 14, sy = y0 + 70;
    api.rect(sx, sy, 38, 15, th.carpet); api.rect(sx, sy, 38, 2, th.wallDark);
    const n = state.figures.length;
    for (let i = 0; i < n; i++) {
      const f = state.figures[i];
      if (i < 4) figure(sx + 6 + i * 8, sy + 3, f, true);
      else figure(sx + 36 + (i - 4) * 24, sy + 24, f, false);
    }
    api.rect(sx - 3, sy + 6, 4, 11, th.wallDark); api.rect(sx + 37, sy + 6, 4, 11, th.wallDark); api.rect(sx, sy + 11, 38, 6, th.wallDark);
    if (!n) api.text('nobody on break', sx + 40, sy + 24, th.muted, 5, 'center');
    // trophy shelf
    const bx = x0 + 96, by = y0 + 37;
    api.rect(bx + 40, by - 2, 96, 76, th.wallDark); api.rect(bx + 42, by, 92, 72, th.floorDark);
    api.rect(bx + 42, by + 33, 92, 3, th.floor); api.rect(bx + 42, by + 69, 92, 3, th.floor);
    api.text('RECORDS', x0 + 186, y0 + 16, th.accent, 5, 'center');
    for (let i = 0; i < 4; i++) {
      const r = state.records[i]; if (!r) continue;
      const cx = bx + 46 + (i % 2) * 44, cy = by + 4 + (i >> 1) * 36;
      const earned = !!r.job, tint = earned ? th.accent : th.stale;
      api.rect(cx + 9, cy + 7, 8, 2, tint); api.rect(cx + 7, cy + 5, 12, 2, tint); api.rect(cx + 7, cy, 12, 5, tint);
      api.rect(cx + 5, cy + 1, 2, 3, tint); api.rect(cx + 19, cy + 1, 2, 3, tint);
      api.rect(cx + 11, cy + 9, 4, 4, tint); api.rect(cx + 8, cy + 13, 10, 2, th[r.col]);
      if (earned) api.rect(cx + 8, cy + 1, 2, 3, th.paper);
      api.text(r.value, cx + 13, cy + 19, earned ? th.paper : th.muted, 5, 'center');
      api.text(r.short, cx + 13, cy + 26, th.muted, 5, 'center');
    }
  }

  /* ---- panel */
  function openShelf() {
    const show = () => api.panel.open({
      title: 'Trophy shelf', onClose() { api.camera.reset(); },
      build(el) { buildPanel(el); },
    });
    const z = api.camera.zoomTo({ x: room.x, y: room.y, w: room.w, h: room.h }, 400);
    if (z && typeof z.then === 'function') z.then(show); else show();
  }
  function buildPanel(el) {
    const mk = (tag, props, kids) => api.el(tag, props, kids);
    const list = mk('ul', { className: 'krl-list' });
    state.records.forEach(r => {
      const j = r.job;
      const head = mk('div', { className: 'krl-head' }, [mk('strong', { text: r.title }), mk('span', { className: 'krl-val', text: r.value })]);
      const kids = [head];
      if (j) {
        kids.push(mk('div', { className: 'krl-job', text: (j.short || j.id) + ' - ' + String(j.summary || '').slice(0, 120) }));
        kids.push(mk('div', { className: 'krl-note', text: r.detail + (j.repo ? ' - ' + j.repo : '') }));
        kids.push(mk('button', { type: 'button', text: 'open job ' + (j.short || ''), 'aria-label': 'Open job ' + (j.short || j.id) + ' (' + r.title + ')',
          on: { click() { const id = j.id; api.panel.close(); api.openJob(id); } } }));
      } else kids.push(mk('div', { className: 'krl-note', text: r.detail }));
      list.appendChild(mk('li', {}, kids));
    });
    el.appendChild(list);
    el.appendChild(mk('p', { className: 'krl-note', text: 'Records come from the ' + state.loaded + ' jobs loaded in this window only. Older jobs ("load older jobs") count once loaded. A record needs a clean finish (exit code 0), except the biggest diff. The hall of fame (top right of the annex) keeps the longer list.' }));
  }

  /* ---- regions and pref */
  function place() {
    const on = state.on;
    if (shelfRegion) { shelfRegion.remove(); shelfRegion = null; }
    if (counterRegion) { counterRegion.remove(); counterRegion = null; }
    if (on) {
      shelfRegion = api.regions.add({ id: 'shelf', x: room.x + 136, y: room.y + 35, w: 96, h: 76, cursor: 'pointer', label: 'Trophy shelf: zoom in and list the records of the loaded jobs', onClick: openShelf });
      counterRegion = api.regions.add({ id: 'coffee', x: room.x + 6, y: room.y + 29, w: 82, h: 31, cursor: 'help', label: 'Coffee counter', onClick() { /* the label is the information */ } });
      counterRegion.update({ label: 'Coffee counter: ' + state.coffee + ' jobs finished today' });
    }
    toggleRegion.update({ label: on ? 'Hide the break room and trophy shelf' : 'Show the break room and trophy shelf' });
  }
  function setOn(v) { state.on = v; api.prefs.set(PREF, v); place(); }

  function drawToggle() {
    const th = api.theme, x = room.x + room.w - 12, y = room.y + 3;
    api.rect(x, y, 9, 9, th.panelEdge); api.rect(x + 1, y + 1, 7, 7, th.panel);
    api.rect(x + 3, y + 4, 3, 1, th.ink); if (!state.on) api.rect(x + 4, y + 3, 1, 3, th.ink);
  }

  krOffice.register({
    name: 'lounge',
    init(a) {
      api = a; room = api.rooms.get(ROOM); hasRoom = true;
      state.on = api.prefs.get(PREF, true) !== false;
      build();
      api.css('.krl-list{list-style:none;margin:0;padding:0;display:grid;gap:10px}.krl-list li{border:1px solid #3d3247;padding:8px;display:grid;gap:4px}' +
        '.krl-head{display:flex;justify-content:space-between;gap:8px}.krl-val{font-weight:bold}.krl-job{overflow-wrap:anywhere}.krl-note{opacity:.8;font-size:.9em;overflow-wrap:anywhere}');
      toggleRegion = api.regions.add({ id: 'toggle', x: room.x + room.w - 12, y: room.y + 3, w: 9, h: 9, cursor: 'pointer', label: 'Hide the break room and trophy shelf',
        onClick() { setOn(!state.on); } });
      place();
      api.on('tick', e => { if (e.changed || state.records.length === 0) recompute(e.jobs, e.now); });
      api.on('pref', e => { if (e.key === PREF) { const v = e.value !== false; if (v !== state.on) { state.on = v; place(); } } });
      const cv = typeof document !== 'undefined' && document.getElementById('cv');
      if (cv && typeof IntersectionObserver === 'function') {
        observer = new IntersectionObserver(es => { es.forEach(en => { state.visible = en.isIntersecting; }); });
        observer.observe(cv);
      }
      recompute(api.jobs(), api.now());
    },
    drawBehind(ctx, t) {
      if (!hasRoom || (typeof document !== 'undefined' && document.hidden) || !state.visible) return;
      if (state.on) drawRoom(ctx, t);
      else { api.text('break room hidden', room.x + room.w / 2, room.y + room.h / 2, api.theme.muted, 5, 'center'); }
      drawToggle();
    },
  });
})();
