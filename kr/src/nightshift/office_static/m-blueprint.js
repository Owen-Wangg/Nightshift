// kr-order: 30
'use strict';
// ns office module "blueprint": a ns flow drawn as a blueprint on the boardroom wall.
// Plan, work (one box per task), test, fix rounds, review and integrate are connected boxes coloured by the state of
// their job. A click on the sheet opens a larger blueprint in a panel; each box there opens its job.
// A job that carries flow data (flow, step, task, round, depends_on: written by ns flow into the job spec) gives the
// exact structure. Older jobs have none: then the jobs of one batch are grouped by their role instead.
// All job text is untrusted: it only reaches the page through textContent and attributes (api.el).
(function () {
  const NAME = 'blueprint', PREF = 'blueprint';
  const MAX_FLOWS = 12, MAX_EDGES = 60;
  const STATE_WORD = { running: 'running', blocked: 'blocked', stale: 'stale', done: 'done', failed: 'failed', pending: 'not started' };
  const SHORT = { plan: 'PLN', work: 'WRK', test: 'TST', fix: 'FIX', review: 'REV', integrate: 'INT', 'final-test': 'FIN' };
  const LONG = { plan: 'Plan', work: 'Work', test: 'Test', fix: 'Fix', review: 'Review', integrate: 'Integrate', 'final-test': 'Final test' };
  const SHEET = { x: 232, y: 42, w: 236, h: 40 };   // on the back wall of the boardroom, over the projector screen
  const ROLE_STEP = { ceo: 'plan', research: 'plan', dev: 'work', qa: 'test', ops: 'test', board: 'review' };

  // ---- model: pure functions of the job list, tested in Node without a page
  // Order of the steps in time: plan, work, then per round r: fix r, test r, review r; integrate and final test last.
  function rank(kind, round) {
    if (kind === 'plan') return 0;
    if (kind === 'work') return 1;
    if (kind === 'fix') return 3 * round + 1;
    if (kind === 'test') return 3 * round + 2;
    if (kind === 'review') return 3 * round + 3;
    return kind === 'integrate' ? 1000 : 1001;
  }
  function colLabel(kind, round, long) {
    const base = long ? LONG[kind] : SHORT[kind];
    if (kind === 'integrate' || kind === 'final-test' || kind === 'plan' || kind === 'work') return base;
    if (kind === 'fix') return base + (long ? ' ' : '') + round;
    return round ? base + (long ? ' ' : '') + (round + 1) : base;   // a second test or review is "Test 2"
  }
  function nodeState(job) {
    if (job.state === 'stale') return 'stale';
    if (job.state === 'finished') return job.exit_code === 0 ? 'done' : 'failed';
    return job.activity === 'blocked' ? 'blocked' : 'running';
  }
  function stepOf(job) {   // { kind, round, task } for a job, from its flow data or, without it, from its role
    if (job.flow && job.step) return { kind: job.step, round: job.round | 0, task: job.task || null };
    if (job.mode === 'resume') return { kind: 'fix', round: 1, task: null };
    return { kind: ROLE_STEP[job.role] || 'work', round: 0, task: null };
  }
  function buildFlow(name, jobs, structured) {
    const cols = new Map(), index = new Map();
    let newest = '';
    jobs.forEach(job => {
      const s = stepOf(job), key = s.kind + ':' + s.round;
      let col = cols.get(key);
      if (!col) { col = { key, kind: s.kind, round: s.round, rank: rank(s.kind, s.round), nodes: [], ghost: false }; cols.set(key, col); }
      const node = { id: job.id, job, task: s.task, state: nodeState(job), ghost: false, col, deps: job.depends_on || [] };
      col.nodes.push(node); index.set(job.id, node);
      if ((job.started_at || '') > newest) newest = job.started_at || '';
    });
    const columns = Array.from(cols.values()).sort((a, b) => a.rank - b.rank);
    columns.forEach(c => c.nodes.sort((a, b) => (a.task || '').localeCompare(b.task || '') || (a.job.started_at || '').localeCompare(b.job.started_at || '')));
    const last = columns.length ? columns[columns.length - 1].rank : 0;
    if (structured) {   // steps a flow has not reached yet are drawn dashed; a plan that was never started is not expected
      const round = columns.reduce((m, c) => Math.max(m, c.round), 0);
      [['test', round], ['review', round], ['integrate', 0], ['final-test', 0]].forEach(([kind, r]) => {
        if (rank(kind, r) <= last || columns.some(c => c.kind === kind && c.round === r)) return;
        const col = { key: kind + ':' + r, kind, round: r, rank: rank(kind, r), nodes: [], ghost: true };
        col.nodes.push({ id: 'ghost-' + kind, job: null, task: null, state: 'pending', ghost: true, col, deps: [] });
        columns.push(col);
      });
    }
    const edges = [];
    columns.forEach((col, i) => {
      let prev = null;
      for (let k = i - 1; k >= 0 && !prev; k--) if (columns[k].nodes.length) prev = columns[k];
      col.nodes.forEach(node => {
        const explicit = node.deps.map(d => index.get(d)).filter(Boolean);
        let from = explicit;
        if (!from.length && prev) {   // no recorded dependency: the same task one step earlier, else the whole step before
          const same = node.task ? prev.nodes.filter(p => p.task === node.task) : [];
          from = same.length ? same : prev.nodes;
        }
        from.forEach(p => { if (edges.length < MAX_EDGES && p !== node) edges.push([p, node]); });
      });
    });
    const live = columns.some(c => c.nodes.some(n => n.state === 'running' || n.state === 'blocked'));
    const lastReal = columns.filter(c => !c.ghost).pop();
    let state = 'done';
    if (live) state = 'running';
    else if (lastReal && lastReal.nodes.some(n => n.state === 'failed')) state = 'failed';
    else if (columns.some(c => c.ghost)) state = 'stopped';
    return { name, structured, columns, edges, state, count: jobs.length, newest };
  }
  function buildFlows(jobs) {
    const groups = new Map();
    (jobs || []).forEach(job => {
      let key = null, structured = false, name = '';
      if (job.flow && job.step) { key = 'f:' + job.flow; structured = true; name = job.flow; }
      else if (job.batch) { key = 'b:' + job.batch; name = job.batch; }
      if (!key) return;
      let g = groups.get(key);
      if (!g) { g = { name, structured, jobs: [] }; groups.set(key, g); }
      g.jobs.push(job);
    });
    const flows = [];
    groups.forEach(g => { if (g.structured || g.jobs.length >= 2) flows.push(buildFlow(g.name, g.jobs, g.structured)); });
    const live = f => (f.state === 'running' ? 1 : 0);
    flows.sort((a, b) => live(b) - live(a) || (a.newest < b.newest ? 1 : a.newest > b.newest ? -1 : 0));
    return flows.slice(0, MAX_FLOWS);
  }

  // ---- the sheet on the wall: a layout computed once per change, then plain rectangles per frame
  function layoutSheet(flow) {
    const cols = flow.columns, n = Math.max(1, cols.length), inner = SHEET.w - 12;
    const pitch = inner / n, bw = Math.max(4, Math.min(18, Math.floor(pitch - 5))), bh = 4, rowPitch = 5, top = SHEET.y + 13;
    const boxes = [], pos = new Map(), labels = [], more = [];
    cols.forEach((col, i) => {
      const x = Math.round(SHEET.x + 6 + i * pitch + (pitch - bw) / 2);
      labels.push({ s: colLabel(col.kind, col.round, false), x: x + bw / 2 });
      const shown = col.nodes.length > 4 ? 3 : col.nodes.length;
      col.nodes.forEach((node, k) => {
        const y = top + Math.min(k, shown) * rowPitch;
        if (k < shown) boxes.push({ x, y, w: bw, h: bh, state: node.state, ghost: node.ghost });
        pos.set(node, { x, y: Math.min(y, top + 3 * rowPitch) });
      });
      if (col.nodes.length > 4) more.push({ s: '+' + (col.nodes.length - 3), x: x + bw / 2, y: top + 3 * rowPitch + 2 });
    });
    const segs = [];
    flow.edges.forEach(([a, b]) => {
      const p = pos.get(a), q = pos.get(b);
      if (!p || !q) return;
      const x1 = p.x + bw, x2 = q.x, y1 = p.y + 2, y2 = q.y + 2, mid = Math.round((x1 + x2) / 2);
      if (x2 <= x1) return;
      segs.push({ x: x1, y: y1, w: mid - x1 + 1, h: 1 });
      if (y1 !== y2) segs.push({ x: mid, y: Math.min(y1, y2), w: 1, h: Math.abs(y2 - y1) + 1 });
      segs.push({ x: mid, y: y2, w: x2 - mid, h: 1 });
    });
    const word = flow.state === 'stopped' ? 'stopped' : flow.state;
    return { boxes, segs, labels, more, title: flow.name.toUpperCase().slice(0, 28), status: word.toUpperCase() };
  }

  // ---- the module
  let drawer = null;
  krOffice.register({
    name: NAME,
    buildFlows,   // for tests
    drawFront(ctx, t) { if (drawer) drawer(ctx, t); },
    init(api) {
      const th = api.theme;
      let on = !!api.prefs.get(PREF, true);
      let flows = [], sheet = null, sheetKey = null;
      const colorOf = { running: th.accent, blocked: th.blocked, stale: th.stale, done: th.good, failed: th.bad, pending: th.ink };

      function refresh(jobs) {
        flows = buildFlows(jobs);
        const f = flows[0];
        const key = f ? f.name + '|' + f.columns.map(c => c.key + c.nodes.map(n => n.id + n.state).join(',')).join(';') + f.edges.length : '';
        if (key === sheetKey) return;
        sheetKey = key;
        sheet = f ? layoutSheet(f) : null;
        sheetRegion.update({ label: label() });
      }
      const label = () => !on ? 'Flow blueprint is hidden. Show it on the boardroom wall'
        : flows.length ? 'Open the flow blueprint: ' + flows[0].name + ', ' + flows[0].state + (flows.length > 1 ? ', and ' + (flows.length - 1) + ' more' : '')
          : 'Open the flow blueprint (no flow yet)';
      // the sheet's region opens the panel; a small roll in its corner switches the sheet on or off
      const sheetRegion = api.regions.add({ id: 'sheet', x: SHEET.x, y: SHEET.y, w: SHEET.w - 14, h: SHEET.h, label: label(), cursor: 'pointer', onClick: () => open() });
      const toggle = api.regions.add({ id: 'toggle', x: SHEET.x + SHEET.w - 12, y: SHEET.y, w: 12, h: 10, z: 1, cursor: 'pointer',
        label: on ? 'Hide the flow blueprint from the wall' : 'Show the flow blueprint on the wall', onClick: () => api.prefs.set(PREF, !on) });
      api.on('pref', e => {
        if (e.key !== PREF) return;
        on = !!e.value;
        toggle.update({ label: on ? 'Hide the flow blueprint from the wall' : 'Show the flow blueprint on the wall' });
        sheetRegion.update({ label: label(), w: on ? SHEET.w - 14 : 1, h: on ? SHEET.h : 1 });
      });
      api.on('tick', e => { if (e.changed || sheetKey === null) refresh(e.jobs || []); });
      if (api.demo.active) annotateDemo();
      refresh(api.jobs());

      // ---- drawing
      function paper(x, y, w, h) {
        api.rect(x + 1, y + 2, w, h, th.shadow);
        api.rect(x, y, w, h, th.info);
      }
      drawer = function (ctx, t) {
        // the roll in the corner stays when the sheet is hidden
        const rx = SHEET.x + SHEET.w - 12, ry = SHEET.y;
        if (!on) { api.rect(rx, ry + 2, 12, 5, th.paper); api.rect(rx, ry + 2, 2, 5, th.accent); api.rect(rx + 10, ry + 2, 2, 5, th.accent); return; }
        if (api.camera.zoomed()) {   // zoomed on another part of the world: nothing to draw here
          const c = api.camera.state().rect;
          if (c && (c.x > SHEET.x + SHEET.w || c.x + c.w < SHEET.x || c.y > SHEET.y + SHEET.h || c.y + c.h < SHEET.y)) return;
        }
        paper(SHEET.x, SHEET.y, SHEET.w, SHEET.h);
        ctx.globalAlpha = 0.62; api.rect(SHEET.x, SHEET.y, SHEET.w, SHEET.h, th.metal); ctx.globalAlpha = 0.14;
        for (let gx = SHEET.x + 8; gx < SHEET.x + SHEET.w; gx += 8) api.rect(gx, SHEET.y, 1, SHEET.h, th.ink);
        for (let gy = SHEET.y + 8; gy < SHEET.y + SHEET.h; gy += 8) api.rect(SHEET.x, gy, SHEET.w, 1, th.ink);
        ctx.globalAlpha = 1;
        api.rect(SHEET.x, SHEET.y, SHEET.w, 1, th.ink); api.rect(SHEET.x, SHEET.y + SHEET.h - 1, SHEET.w, 1, th.ink);
        api.rect(SHEET.x, SHEET.y, 1, SHEET.h, th.ink); api.rect(SHEET.x + SHEET.w - 1, SHEET.y, 1, SHEET.h, th.ink);
        api.rect(SHEET.x + 2, SHEET.y + 2, 2, 2, th.accent); api.rect(SHEET.x + SHEET.w - 4, SHEET.y + SHEET.h - 4, 2, 2, th.accent);
        api.rect(rx, ry + 2, 12, 5, th.paper); api.rect(rx, ry + 2, 2, 5, th.accent); api.rect(rx + 10, ry + 2, 2, 5, th.accent);
        if (!sheet) { api.text('FLOW BLUEPRINT', SHEET.x + SHEET.w / 2, SHEET.y + 15, th.ink, 6, 'center'); api.text('no ns flow running', SHEET.x + SHEET.w / 2, SHEET.y + 27, th.muted, 5, 'center'); return; }
        api.text(sheet.title, SHEET.x + 6, SHEET.y + 6, th.accent, 5, 'left');
        api.text(sheet.status + (flows.length > 1 ? '  +' + (flows.length - 1) : ''), SHEET.x + SHEET.w - 16, SHEET.y + 6, th.ink, 4.5, 'right');
        ctx.globalAlpha = 0.85;
        for (let i = 0; i < sheet.segs.length; i++) { const s = sheet.segs[i]; api.rect(s.x, s.y, s.w, s.h, th.ink); }
        ctx.globalAlpha = 1;
        const pulse = !api.reduced() && Math.floor(t * 2) % 2 === 0;
        for (let i = 0; i < sheet.boxes.length; i++) {
          const b = sheet.boxes[i];
          if (b.ghost) { api.rect(b.x, b.y, b.w, 1, th.muted); api.rect(b.x, b.y + b.h - 1, b.w, 1, th.muted); api.rect(b.x, b.y, 1, b.h, th.muted); api.rect(b.x + b.w - 1, b.y, 1, b.h, th.muted); continue; }
          api.rect(b.x - 1, b.y - 1, b.w + 2, b.h + 2, th.panel);
          api.rect(b.x, b.y, b.w, b.h, colorOf[b.state]);
          if (b.state === 'running' && pulse) api.rect(b.x + 1, b.y + 1, b.w - 2, b.h - 2, th.paper);
        }
        for (let i = 0; i < sheet.labels.length; i++) { const l = sheet.labels[i]; api.text(l.s, l.x, SHEET.y + SHEET.h - 5, th.ink, 4, 'center'); }
        for (let i = 0; i < sheet.more.length; i++) { const m = sheet.more[i]; api.text(m.s, m.x, m.y, th.ink, 4, 'center'); }
      };

      // ---- the panel
      api.css(css(th));
      function open() {
        refresh(api.jobs());
        let shown = 0, drawLines = null;
        const panel = api.panel.open({ title: 'Flow blueprint', build(el) {
          const tabs = api.el('div', { className: 'bp-tabs', role: 'group', 'aria-label': 'Flows' });
          const info = api.el('p', { className: 'bp-info' });
          const wrap = api.el('div', { className: 'bp-wrap' });
          const legend = api.el('div', { className: 'bp-legend', 'aria-hidden': 'true' },
            ['running', 'done', 'failed', 'blocked', 'stale', 'pending'].map(s => api.el('span', {}, [api.el('i', { className: 'bp-sw bp-s-' + s }), STATE_WORD[s]])));
          const switchBtn = api.el('button', { type: 'button', className: 'bp-btn', on: { click: () => { api.prefs.set(PREF, !on); paintSwitch(); } } });
          function paintSwitch() { switchBtn.textContent = 'Blueprint on the wall: ' + (on ? 'on (turn off)' : 'off (turn on)'); }
          paintSwitch();
          function draw() {
            const f = flows[shown];
            tabs.textContent = '';
            if (flows.length > 1) flows.forEach((fl, i) => tabs.appendChild(api.el('button', { type: 'button', className: 'bp-btn', 'aria-pressed': i === shown ? 'true' : 'false',
              text: fl.name + ' (' + fl.state + ')', on: { click: () => { shown = i; draw(); } } })));
            wrap.textContent = '';
            if (!f) { info.textContent = 'No ns flow has run yet. Start one with ns flow; its jobs are drawn here as plan, work, test, review and integrate boxes.'; drawLines = null; return; }
            info.textContent = f.name + ': ' + f.state + ', ' + f.count + ' job' + (f.count === 1 ? '' : 's') + (f.structured ? '' : '. Grouped by batch and role: these jobs carry no flow data.');
            const inner = api.el('div', { className: 'bp-in' });
            const canvas = api.el('canvas', { className: 'bp-lines', 'aria-hidden': 'true' });
            const colsEl = api.el('div', { className: 'bp-cols' });
            const els = new Map();
            f.columns.forEach(col => {
              const nodes = col.nodes.map(n => {
                const word = STATE_WORD[n.state];
                if (n.ghost) return api.el('div', { className: 'bp-n bp-s-pending', 'aria-label': colLabel(col.kind, col.round, true) + ' not started', 'data-state': 'pending' }, [api.el('b', { text: '-' }), api.el('small', { text: word })]);
                const b = api.el('button', { type: 'button', className: 'bp-n bp-s-' + n.state, 'data-job': n.id, 'data-state': n.state, title: String(n.job.summary || ''),
                  'aria-label': (n.task ? n.task + ', ' : '') + colLabel(col.kind, col.round, true) + ', job ' + n.job.short + ', ' + word + '. Open the job',
                  on: { click: () => { panel.close(); api.openJob(n.id); } } },
                [api.el('b', { text: n.task || n.job.short }), api.el('small', { text: '#' + n.job.short + ' ' + word })]);
                els.set(n, b); return b;
              });
              colsEl.appendChild(api.el('div', { className: 'bp-col' }, [api.el('h4', { text: colLabel(col.kind, col.round, true) }), api.el('div', { className: 'bp-stack' }, nodes)]));
              col.nodes.forEach((n, i) => { if (n.ghost) els.set(n, nodes[i]); });
            });
            inner.appendChild(canvas); inner.appendChild(colsEl); wrap.appendChild(inner);
            drawLines = () => {
              const box = inner.getBoundingClientRect(), c2 = canvas.getContext('2d');
              canvas.width = Math.ceil(box.width); canvas.height = Math.ceil(box.height);
              c2.clearRect(0, 0, canvas.width, canvas.height);
              c2.fillStyle = th.ink; c2.globalAlpha = 0.75;
              f.edges.forEach(([a, b]) => {
                const ea = els.get(a), eb = els.get(b);
                if (!ea || !eb) return;
                const ra = ea.getBoundingClientRect(), rb = eb.getBoundingClientRect();
                const x1 = Math.round(ra.right - box.left), x2 = Math.round(rb.left - box.left), y1 = Math.round(ra.top + ra.height / 2 - box.top), y2 = Math.round(rb.top + rb.height / 2 - box.top);
                if (x2 <= x1) return;
                const mid = Math.round((x1 + x2) / 2);
                c2.fillRect(x1, y1, mid - x1 + 2, 2); c2.fillRect(mid, Math.min(y1, y2), 2, Math.abs(y2 - y1) + 2); c2.fillRect(mid, y2, x2 - mid, 2);
              });
            };
            drawLines();
          }
          el.appendChild(tabs); el.appendChild(info); el.appendChild(legend); el.appendChild(wrap); el.appendChild(switchBtn);
          draw();
          window.requestAnimationFrame(() => { if (drawLines) drawLines(); });   // once the dialog has its final size
        } });
        if (panel && panel.dialog) panel.dialog.style.width = 'min(960px, 94vw)';
        if (panel) window.requestAnimationFrame(() => { if (drawLines) drawLines(); });
      }

      // ---- demo: the plain ?demo=1 page has no ns flow, so some of its finished and running jobs are given the flow
      // data ns flow writes (a plan, three tasks, tests, a fix round in progress). Only annotations: no job is added.
      function annotateDemo() {
        const jobs = window.krDemo && window.krDemo.jobs;
        if (!Array.isArray(jobs) || jobs.some(j => j.flow)) return;
        const by = h => jobs.find(j => j.short === h);
        const set = (h, step, task, round, deps) => {
          const j = by(h);
          if (j) Object.assign(j, { flow: 'orders', step, task, round, depends_on: deps.map(d => (by(d) || {}).id).filter(Boolean) });
        };
        set('aab1', 'plan', null, 0, []);
        set('77d5', 'work', 'api', 0, ['aab1']); set('88e8', 'work', 'ui', 0, ['aab1']); set('dd44', 'work', 'docs', 0, ['aab1']);
        set('99a0', 'test', 'api', 0, ['77d5']); set('cc33', 'test', 'ui', 0, ['88e8']); set('4410', 'test', 'docs', 0, ['dd44']);
        set('a3e1', 'fix', 'ui', 1, ['cc33']);
      }
    },
  });

  function css(th) {
    const px = 'font-family: ui-monospace, Menlo, Consolas, monospace;';
    return '.bp-info { margin: 0 0 6px; color: ' + th.ink + '; font-size: 13px; }'
      + '.bp-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }'
      + '.bp-btn { ' + px + ' background: ' + th.panelEdge + '; color: ' + th.ink + '; border: 2px solid ' + th.muted + '; padding: 3px 8px; font-size: 12px; cursor: pointer; }'
      + '.bp-btn[aria-pressed="true"] { border-color: ' + th.accent + '; color: ' + th.accent + '; }'
      + '.bp-btn:focus-visible, .bp-n:focus-visible { outline: 2px solid ' + th.accent + '; outline-offset: 2px; }'
      + '.bp-legend { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 0 0 8px; font-size: 11px; color: ' + th.muted + '; }'
      + '.bp-sw { display: inline-block; width: 10px; height: 10px; margin-right: 4px; border: 2px solid; vertical-align: -1px; }'
      + '.bp-wrap { overflow: auto; background: ' + th.metal + '; border: 2px solid ' + th.info + '; padding: 10px; margin-bottom: 8px; max-height: 60vh; }'
      + '.bp-in { position: relative; width: max-content; min-width: 100%; }'
      + '.bp-lines { position: absolute; left: 0; top: 0; pointer-events: none; image-rendering: pixelated; }'
      + '.bp-cols { position: relative; display: flex; gap: 20px; align-items: flex-start; }'
      + '.bp-col h4 { margin: 0 0 6px; font-size: 11px; color: ' + th.accent + '; text-transform: uppercase; letter-spacing: 1px; }'
      + '.bp-stack { display: flex; flex-direction: column; gap: 8px; }'
      + '.bp-n { ' + px + ' display: flex; flex-direction: column; align-items: flex-start; gap: 1px; min-width: 92px; text-align: left; padding: 4px 8px; font-size: 12px;'
      + ' background: ' + th.panel + '; color: ' + th.ink + '; border: 2px solid; border-left-width: 8px; border-radius: 0; }'
      + 'button.bp-n { cursor: pointer; }'
      + '.bp-n small { font-size: 10px; color: ' + th.muted + '; }'
      + '.bp-n b { max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }'
      + ['running', 'done', 'failed', 'blocked', 'stale'].map(s => '.bp-s-' + s + ' { border-color: ' + ({ running: th.accent, done: th.good, failed: th.bad, blocked: th.blocked, stale: th.stale })[s] + '; }').join('')
      + '.bp-s-pending { border-color: ' + th.muted + '; border-style: dashed; }'
      + '.bp-sw.bp-s-pending { background: none; }';
  }
})();
