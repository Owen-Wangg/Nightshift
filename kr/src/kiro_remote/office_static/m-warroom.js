// kr-order: 20
'use strict';
// kr office module "warroom": the batch war room. Each kr fan or kr flow batch (the job field `batch`) gets a table with a plaque
// (the batch name), one chair per job, a job token per job on To do / Doing / Done lanes and a progress bar. A click or Enter on a
// table zooms in and opens a panel with the jobs, states, run times, guard blocks and a button that opens each job.
// At most three tables fit; the rest is "+N more", which opens a list of every batch. Pref "warroom" (default on) switches it off.
// Job text is untrusted: the canvas gets it through fillText only (control and bidi characters removed), the panel through textContent.
(function () {
  const ROOM = 'warroom', NAME = 'warroom', PREF = 'warroom';
  const MAX_TABLES = 3, MAX_SEATS = 8, PITCH = 75, CELL_W = 72, CELL_H = 68, TOKEN_PITCH = 7;
  const CLEAN = /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g;
  const clean = (s, n) => { s = String(s === null || s === undefined ? '' : s).replace(CLEAN, ''); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };
  const keyOf = j => (j.state === 'finished' ? (j.exit_code === 0 ? 'done' : 'failed') : j.state === 'stale' ? 'stale' : j.activity === 'blocked' ? 'blocked' : 'running');
  const colOf = k => (k === 'done' || k === 'failed' ? 2 : 1);   // 0 To do is where a new token starts; every known job is doing or done
  const dur = s => {
    if (s === null || s === undefined || !isFinite(s)) return '-';
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return h ? h + 'h ' + m + 'm' : (m ? m + 'm ' + (s % 60) + 's' : s + 's');
  };
  const plural = (n, w) => n + ' ' + (n === 1 ? w : w === 'batch' ? 'batches' : w + 's');

  let draw = null;   // set by init: the draw function closes over the module's state
  krOffice.register({
    name: NAME,
    init(api) {
      const room = api.rooms.get(ROOM), th = api.theme;
      const stateColor = { running: th.info, blocked: th.blocked, done: th.good, failed: th.bad, stale: th.stale };
      let on = api.prefs.get(PREF, true) !== false;
      let batches = [];           // every batch, newest activity first: { name, jobs: [job], done, failed, blocked, total, active }
      let shown = [];             // the batches that have a table (at most MAX_TABLES)
      let more = 0;
      let first = true, stamp = 0;
      let hover = -1, visible = true;
      const tokens = new Map();   // job id -> { x, y, tx, ty, color, seen }; reused between polls
      const regionOf = [];        // one region per table, then the "+N more" or "turn on" region
      let moreRegion = null;
      let openName = null, openPanel = null;

      // ?demo=1#warroom=demo adds the demo's extra jobs (a third batch that is nearly done); the plain demo keeps its 21 jobs and 2 batches
      if (api.demo.active && api.flag('warroom') === 'demo') api.demo.want('jobs');   // init runs before the first poll

      api.css('.kr-wr-sum { margin: 0 0 8px; color: ' + th.ink + '; } .kr-wr-bar { display: flex; height: 8px; background: ' + th.wallDark + '; border: 1px solid ' + th.panelEdge + '; margin-bottom: 8px; }'
        + ' .kr-wr-bar span { display: block; height: 100%; } .kr-wr-job { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; padding: 6px 0; border-top: 1px solid ' + th.panelEdge + '; }'
        + ' .kr-wr-job p { margin: 0; } .kr-wr-dim { color: ' + th.muted + '; font-size: 12px; } .kr-wr-job button, .kr-wr-list button, .kr-wr-opt button { font: inherit; cursor: pointer; }'
        + ' .kr-wr-st { font-weight: bold; } .kr-wr-list button { display: block; width: 100%; text-align: left; margin-bottom: 4px; padding: 4px 6px; }');

      // ---- the model: rebuilt from the jobs of each poll, never in the draw loop
      function build(list, initial) {
        const by = new Map();
        list.forEach(j => {
          if (!j || !j.batch) return;
          const name = String(j.batch);
          if (!by.has(name)) by.set(name, []);
          by.get(name).push(j);
        });
        batches = Array.from(by, ([name, jobs]) => {
          jobs.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
          const b = { name, label: clean(name, 15), jobs, total: jobs.length, done: 0, failed: 0, blocked: 0, newest: jobs[jobs.length - 1].id };
          jobs.forEach(j => { const k = keyOf(j); if (k === 'done') b.done++; else if (k === 'failed') b.failed++; else if (k === 'blocked') b.blocked++; });
          b.active = b.done + b.failed < b.total;
          return b;
        });
        batches.sort((a, b) => (a.active !== b.active ? (a.active ? -1 : 1) : a.newest < b.newest ? 1 : a.newest > b.newest ? -1 : 0));
        shown = batches.slice(0, MAX_TABLES);
        more = batches.length - shown.length;
        const seen = ++stamp;
        shown.forEach((b, s) => {
          const cx = room.x + 3 + s * PITCH, tx = cx + 4, ty = room.y + 20 + 15;
          b.seats = Math.min(b.total, MAX_SEATS);
          const count = [0, 0, 0];
          b.jobs.forEach((j, i) => {
            if (i >= MAX_SEATS) return;
            const k = keyOf(j), col = colOf(k), n = count[col]++;
            const x = tx + 2 + col * 21 + (n % 3) * TOKEN_PITCH, y = ty + 11 + Math.floor(n / 3) * TOKEN_PITCH;
            let t = tokens.get(j.id);
            if (!t) {
              t = { x: initial || api.reduced() ? x : tx + 2 + (n % 3) * TOKEN_PITCH, y, tx: x, ty: y, color: stateColor[k], seen };   // a new job starts at To do
              tokens.set(j.id, t);
            }
            t.tx = x; t.ty = y; t.color = stateColor[k]; t.seen = seen;
            if (api.reduced()) { t.x = x; t.y = y; }
          });
        });
        tokens.forEach((t, id) => { if (t.seen !== seen) tokens.delete(id); });
        syncRegions();
      }

      // ---- regions: one per table, plus "+N more" (or "turn on" while the pref is off)
      function syncRegions() {
        const want = on ? shown.length : 0;
        while (regionOf.length > want) regionOf.pop().remove();
        for (let s = 0; s < want; s++) {
          const b = shown[s], patch = { x: room.x + 3 + s * PITCH, y: room.y + 20, w: CELL_W, h: CELL_H,
            label: 'Batch ' + clean(b.name, 40) + ': ' + b.done + ' of ' + plural(b.total, 'job') + ' done' + (b.failed ? ', ' + b.failed + ' failed' : '') + '. Open the batch panel' };
          if (regionOf[s]) regionOf[s].update(patch);
          else {
            const slot = s;
            regionOf.push(api.regions.add(Object.assign({ id: 'warroom-table-' + s, cursor: 'pointer',
              onClick: () => { if (shown[slot]) openBatch(shown[slot].name); },
              onHover: (h) => { if (h) hover = slot; else if (hover === slot) hover = -1; } }, patch)));
          }
        }
        const rid = !on ? 'warroom-on' : (more > 0 ? 'warroom-more' : '');
        if (moreRegion && moreRegion.id !== rid) { moreRegion.remove(); moreRegion = null; }
        if (rid && !moreRegion) {
          moreRegion = api.regions.add({ id: rid, x: room.x + 3, y: room.y + room.h - 16, w: room.w - 6, h: 13, cursor: 'pointer',
            label: on ? '' : 'The war room is off. Turn it on',
            onClick: () => { if (!on) api.prefs.set(PREF, true); else openList(); } });
        }
        if (moreRegion && on) moreRegion.update({ label: plural(more, 'batch') + ' not shown. Open the list of all batches' });
      }

      // ---- panels
      const field = (parent, label, value) => parent.appendChild(api.el('p', { className: 'kr-wr-dim' }, [label + ': ', api.el('span', { text: value })]));
      function closePanel() { if (openPanel) { const p = openPanel; openPanel = null; openName = null; p.close(); } }
      function fillBatch(el, b) {
        el.textContent = '';
        const pct = b.total ? Math.round(100 * (b.done + b.failed) / b.total) : 0;
        el.appendChild(api.el('p', { className: 'kr-wr-sum', text: b.done + ' done, ' + b.failed + ' failed, ' + (b.total - b.done - b.failed) + ' still working, ' + plural(b.total, 'job') + ' (' + pct + '%)' }));
        el.appendChild(api.el('div', { className: 'kr-wr-bar', role: 'img', 'aria-label': pct + ' percent of the jobs have ended' }, [
          api.el('span', { style: { width: (100 * b.done / (b.total || 1)) + '%', background: th.good } }),
          api.el('span', { style: { width: (100 * b.failed / (b.total || 1)) + '%', background: th.bad } })]));
        b.jobs.forEach(j => {
          const k = keyOf(j), blocks = Number(j.blocked) || 0;
          const left = api.el('div', {}, [
            api.el('p', {}, [api.el('span', { className: 'kr-wr-st', text: k, style: { color: stateColor[k] } }), '  ' + clean(j.short, 12) + '  ' + clean(j.summary, 90)])]);
          const detail = 'run time ' + (j.elapsed_approx ? '~' : '') + dur(j.elapsed) + ', guard blocks ' + blocks + (j.exit_code !== null && j.exit_code !== undefined && j.exit_code !== 0 ? ', exit code ' + Number(j.exit_code) : '');
          left.appendChild(api.el('p', { className: 'kr-wr-dim', text: detail }));
          if (j.blocked_last) left.appendChild(api.el('p', { className: 'kr-wr-dim', text: 'last block: ' + clean(j.blocked_last, 120) }));
          el.appendChild(api.el('div', { className: 'kr-wr-job' }, [left,
            api.el('button', { type: 'button', text: 'Open job', 'aria-label': 'Open job ' + clean(j.short, 12), on: { click: () => { const id = j.id; closePanel(); api.camera.reset(); api.openJob(id); } } })]));
        });
        el.appendChild(api.el('p', { className: 'kr-wr-opt' }, [api.el('button', { type: 'button', text: 'Hide the war room', on: { click: () => { closePanel(); api.camera.reset(); api.prefs.set(PREF, false); } } })]));
      }
      function openBatch(name) {
        const b = batches.find(x => x.name === name);
        if (!b) return;
        closePanel();
        const s = shown.indexOf(b);
        if (s >= 0) api.camera.zoomTo({ x: room.x, y: room.y, w: room.w, h: room.h }, 450);   // the whole room, so the other tables stay in view
        openName = name;
        openPanel = api.panel.open({ title: 'Batch ' + clean(name, 40), build: el => fillBatch(el, b),
          onClose: () => { openPanel = null; openName = null; api.camera.reset(); } });
      }
      function openList() {
        closePanel();
        openPanel = api.panel.open({ title: 'All batches (' + batches.length + ')', build(el) {
          el.className = (el.className ? el.className + ' ' : '') + 'kr-wr-list';
          batches.forEach(b => el.appendChild(api.el('button', { type: 'button',
            text: clean(b.name, 40) + ': ' + b.done + ' of ' + plural(b.total, 'job') + ' done' + (b.failed ? ', ' + b.failed + ' failed' : '') + (b.active ? '' : ' (finished)'),
            on: { click: () => openBatch(b.name) } })));
        }, onClose: () => { openPanel = null; } });
      }

      // ---- events
      api.on('tick', e => {
        build(e.jobs, first); first = false;
        if (openName && openPanel) { const b = batches.find(x => x.name === openName); if (b) fillBatch(openPanel.el, b); }
      });
      api.on('pref', e => {
        if (e.key !== PREF) return;
        on = e.value !== false; build(api.jobs(), true);
      });
      if (typeof IntersectionObserver === 'function') {   // nothing is drawn while the canvas is scrolled out of view
        const cv = document.getElementById('cv');
        if (cv) new IntersectionObserver(es => { es.forEach(x => { visible = x.isIntersecting; }); }).observe(cv);
      }
      build(api.jobs(), true); first = false;

      // ---- drawing (no allocations: the layout comes from the model, tokens glide with a fixed step)
      const rect = api.rect, text = api.text;
      draw = function () {
        if (!visible || document.hidden) return;
        const ink = th.ink;
        text('WAR ROOM', room.x + 4, room.y + 7, th.accent, 5, 'left');
        if (!on) { text('off: click to turn on', room.x + room.w / 2, room.y + 58, th.muted, 5, 'center'); return; }
        if (!shown.length) {
          text('No batch yet', room.x + room.w / 2, room.y + 50, th.muted, 6, 'center');
          text('kr fan and kr flow batches', room.x + room.w / 2, room.y + 62, th.muted, 5, 'center');
          text('get a table here', room.x + room.w / 2, room.y + 70, th.muted, 5, 'center');
          return;
        }
        for (let s = 0; s < shown.length; s++) {
          const b = shown[s], cx = room.x + 3 + s * PITCH, top = room.y + 20, tx = cx + 4, ty = top + 15;
          if (hover === s) { rect(cx - 2, top - 2, CELL_W + 4, 1, th.accent); rect(cx - 2, top + CELL_H + 1, CELL_W + 4, 1, th.accent); rect(cx - 2, top - 2, 1, CELL_H + 4, th.accent); rect(cx + CELL_W + 1, top - 2, 1, CELL_H + 4, th.accent); }
          // plaque
          rect(cx + 2, top, 68, 9, th.metal); rect(cx + 3, top + 1, 66, 7, th.paper);
          text(b.label, cx + 36, top + 5, th.paperInk, 5, 'center');
          // chairs: a head in the colour of the role of a job that is still working
          for (let i = 0; i < b.seats; i++) {
            const j = b.jobs[i], k = keyOf(j), cxs = tx + 4 + (i >> 1) * 15, up = (i & 1) === 0, cyy = up ? top + 10 : ty + 38;
            rect(cxs, cyy, 8, 5, th.wallDark);
            rect(cxs, up ? cyy + 4 : cyy, 8, 1, stateColor[k]);
            if (k === 'running' || k === 'blocked') rect(cxs + 2, cyy + (up ? 0 : 2), 4, 3, th.roles[j.role] || th.ink);
          }
          // table: wood, header, three lanes
          rect(tx - 1, ty - 1, 66, 40, th.floorDark); rect(tx, ty, 64, 38, th.floor);
          rect(tx, ty, 64, 8, th.wallDark);
          text('TO DO', tx + 10, ty + 4, ink, 4, 'center'); text('DOING', tx + 32, ty + 4, ink, 4, 'center'); text('DONE', tx + 53, ty + 4, ink, 4, 'center');
          rect(tx + 21, ty + 8, 1, 22, th.floorDark); rect(tx + 42, ty + 8, 1, 22, th.floorDark);
          // progress bar
          rect(tx + 3, ty + 32, 58, 4, th.wallDark);
          const okw = Math.round(58 * b.done / b.total), badw = Math.round(58 * b.failed / b.total);
          if (okw) rect(tx + 3, ty + 32, okw, 4, th.good);
          if (badw) rect(tx + 3 + okw, ty + 32, badw, 4, th.bad);
          // tokens
          for (let i = 0; i < b.seats; i++) {
            const tk = tokens.get(b.jobs[i].id);
            if (!tk) continue;
            if (tk.x !== tk.tx || tk.y !== tk.ty) {
              if (api.reduced()) { tk.x = tk.tx; tk.y = tk.ty; }
              else {
                const dx = tk.tx - tk.x, dy = tk.ty - tk.y;
                tk.x = Math.abs(dx) < 0.6 ? tk.tx : tk.x + dx * 0.25; tk.y = Math.abs(dy) < 0.6 ? tk.ty : tk.y + dy * 0.25;
              }
            }
            rect(tk.x - 1, tk.y - 1, 6, 6, th.metal); rect(tk.x, tk.y, 4, 4, tk.color);
          }
          // the line under the table
          const parts = b.done + '/' + b.total + ' done' + (b.failed ? ' ' + b.failed + ' bad' : '') + (b.blocked ? ' ' + b.blocked + ' held' : '') + (b.total > MAX_SEATS ? ' +' + (b.total - MAX_SEATS) : '');
          text(parts, cx + 36, ty + 45, b.failed ? th.bad : b.active ? ink : th.good, 5, 'center');
        }
        if (more > 0) text('+' + more + ' more', room.x + room.w / 2, room.y + room.h - 9, th.accent, 5, 'center');
      };
    },
    drawBehind(ctx, t, api) { if (draw) draw(); },
  });
})();
