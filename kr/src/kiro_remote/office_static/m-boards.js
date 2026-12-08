'use strict';
// kr office module "boards": the task whiteboard (sticky notes) and the pull request corkboard (pinned branch cards) hang
// on the back wall of the office as drawn objects. A click, or Enter on the hidden button, zooms the camera into a board and
// opens an expanded version in a dialog: every job, the page's filters kept, a click on a note or card opens the job panel.
// The page's own DOM boards (#wb, #pr) stay as the data source and the fallback: the pref "boards" (default on) hides them
// while the wall boards are drawn, and off brings them back. All job text is untrusted: canvas text and textContent only.
// The wall boards sit where the DOM boards were (x 8..792, y 8..122, the old back wall), not in the annex room "wall".
(function () {
  const WB = { x: 8, y: 8, w: 468, h: 114 }, PB = { x: 488, y: 8, w: 304, h: 114 };
  const PREF = 'boards';
  const COLS = [
    { key: 'prog', title: 'In progress', tone: 'info' }, { key: 'block', title: 'Blocked', tone: 'blocked' },
    { key: 'done', title: 'Done', tone: 'good' }, { key: 'fail', title: 'Failed', tone: 'bad' },
  ];
  const STATE_TONE = { 's-done': 'good', 's-fail': 'bad', 's-block': 'blocked', 's-prog': 'info' };
  const NOTE_W = 54, NOTE_H = 15, NOTE_PITCH = 17, NOTE_ROWS = 5, CARD_W = 92, CARD_H = 21, CARD_PITCH = 24, CARD_ROWS = 4;
  const FONT = 'ui-monospace, Menlo, Consolas, monospace';
  const CSS = 'body.kr-boards-wall #wb, body.kr-boards-wall #pr { visibility: hidden; }'
    + '.kro-overlay.kb-overlay { background: transparent; align-items: flex-end; pointer-events: none; }'
    + '.kro-overlay.kb-overlay .kro-dialog { pointer-events: auto; width: min(1180px, 96vw); max-height: 46vh; margin-bottom: 8px; }'
    + '.kb-bar { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; margin-bottom: 8px; font-size: 13px; color: #b9acc7; }'
    + '.kb-bar label { display: inline-flex; gap: 5px; align-items: center; color: #e8e0d0; }'
    + '.kb-cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; align-items: start; }'
    + '.kb-col h3 { margin: 0 0 6px; font-size: 14px; display: flex; justify-content: space-between; color: #ffd58a; }'
    + '.kb-list { display: flex; flex-direction: column; gap: 6px; }'
    + '.kb-note { font: inherit; text-align: left; border: 0; border-radius: 0; padding: 5px 7px; box-shadow: 2px 2px 0 #0005; display: block; width: 100%; }'
    + '.kb-note:hover, .kb-note:focus-visible { outline: 2px solid #ffd58a; filter: brightness(1.12); }'
    + '.kb-note.sel { outline: 2px solid #fff; }'
    + '.kb-note b { display: block; font-size: 13px; }'
    + '.kb-note span { display: block; font-size: 12px; overflow-wrap: anywhere; }'
    + '.kb-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; align-items: start; }'
    + '.kb-card { background: #f4f6f8; color: #20242b; padding: 7px 9px; border-left: 5px solid #8a8a92; display: flex; flex-direction: column; gap: 4px; box-shadow: 2px 2px 0 #0005; }'
    + '.kb-card.good { border-left-color: #3cb371; } .kb-card.bad { border-left-color: #d62839; } .kb-card.blocked { border-left-color: #e67e22; } .kb-card.info { border-left-color: #3d8bd9; }'
    + '.kb-card .br { font-weight: bold; font-size: 13px; overflow-wrap: anywhere; }'
    + '.kb-card .meta { display: flex; gap: 8px; align-items: center; font-size: 12px; flex-wrap: wrap; }'
    + '.kb-card .meta button { background: #e3e8ee; color: #20242b; border: 1px solid #7b6a58; border-radius: 0; }'
    + '.kb-card .diff { font-size: 12px; color: #3a4048; }'
    + '.kb-card .open { align-self: flex-start; background: #1d6b3a; color: #fff; padding: 2px 9px; font-weight: bold; font-size: 12px; text-decoration: none; }'
    + '.kb-card .open:focus-visible, .kb-card .open:hover { outline: 2px solid #20242b; }'
    + '.kb-card .unv { align-self: flex-start; background: #6b4a1a; color: #fff; padding: 2px 9px; font-size: 12px; }'
    + '.kb-empty { color: #9d8fb0; font-size: 13px; }'
    + '.kb-wallbtn { float: right; font-size: inherit; padding: 0 6px; background: #3d3247; color: #f2ead8; }';
  const clip = (s, n) => { s = String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };
  const hexLum = h => {   // relative luminance of #rrggbb
    const m = /^#([0-9a-f]{6})/i.exec(h); if (!m) return 0.5;
    const v = [0, 2, 4].map(i => { const c = parseInt(m[1].slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
  };
  const contrast = (a, b) => { const x = hexLum(a), y = hexLum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const num = v => (typeof v === 'number' && isFinite(v) ? v : 0);

  let drawer = null;
  krOffice.register({
    name: 'boards',
    init(api) {
      const th = api.theme, B = api.boards;
      if (!B) return;   // an office.js without the board data: the floating boards stay
      const inkOn = {};
      const textOn = bg => inkOn[bg] || (inkOn[bg] = contrast(bg, '#ffffff') >= contrast(bg, th.paperInk) ? '#ffffff' : th.paperInk);
      let on = false, dirty = true, shownVer = -1, scale = 0, shown = [], wallBtn = null;
      const regs = {};
      const oc = document.createElement('canvas');
      const octx = oc.getContext('2d');
      api.css(CSS);

      /* ---- the drawing: into an offscreen canvas, only when the data, the selection, the filters or the scale changed ---- */
      const F = (x, y, w, h, c) => { octx.fillStyle = c; octx.fillRect(x, y, w, h); };
      const TX = (str, x, y, c, size, align) => {
        octx.font = 'bold ' + size + 'px ' + FONT; octx.textAlign = align || 'left'; octx.textBaseline = 'middle'; octx.fillStyle = c; octx.fillText(str, x, y);
      };
      const frame = (b, wood, face) => { F(b.x, b.y + 2, b.w, b.h, th.shadow); F(b.x, b.y, b.w, b.h, wood); F(b.x + 2, b.y + 2, b.w - 4, b.h - 4, face); };
      function drawTasks(by, total) {
        frame(WB, th.floorDark, th.paper);
        F(WB.x + 2, WB.y + 2, WB.w - 4, 10, th.shadow);
        TX('TASKS', WB.x + 6, WB.y + 7.5, th.paperInk, 6);
        const filt = B.active();
        TX((filt ? 'filtered: ' : '') + total + ' job' + (total === 1 ? '' : 's') + ' | click to expand', WB.x + WB.w - 6, WB.y + 7.5, th.paperInk, 5, 'right');
        const colW = (WB.w - 4) / 4;
        COLS.forEach((c, i) => {
          const x0 = Math.round(WB.x + 2 + i * colW), list = by[c.key];
          if (i) F(x0, WB.y + 12, 1, WB.h - 14, th.shadow);
          TX(c.title, x0 + 4, WB.y + 17.5, th.paperInk, 5);
          TX(String(list.length), x0 + Math.round(colW) - 5, WB.y + 17.5, th.paperInk, 5, 'right');
          F(x0 + 3, WB.y + 22, Math.round(colW) - 7, 2, th[c.tone]);
          if (!list.length) { TX(filt ? 'no match' : 'nothing here', x0 + 5, WB.y + 32, th.paperInk, 5); return; }
          const cap = list.length > NOTE_ROWS * 2 ? NOTE_ROWS * 2 - 2 : list.length;
          for (let k = 0; k < cap; k++) {
            const j = list[k], role = j.nrole, bg = th.roles[role] || th.roles.dev, fg = textOn(bg);
            const nx = x0 + 3 + (k % 2) * (NOTE_W + 2), ny = WB.y + 26 + Math.floor(k / 2) * NOTE_PITCH;
            F(nx + 1, ny + 1, NOTE_W, NOTE_H, th.shadow); F(nx, ny, NOTE_W, NOTE_H, bg);
            if (j.id === shownSel) { F(nx - 1, ny - 1, NOTE_W + 2, 1, th.paperInk); F(nx - 1, ny + NOTE_H, NOTE_W + 2, 1, th.paperInk); F(nx - 1, ny, 1, NOTE_H, th.paperInk); F(nx + NOTE_W, ny, 1, NOTE_H, th.paperInk); }
            TX(j.l1, nx + 2, ny + 4.5, fg, 5);
            TX(j.l2, nx + 2, ny + 10.5, fg, 5);
          }
          if (cap < list.length) TX('+' + (list.length - cap) + ' more', x0 + 5, WB.y + 26 + (NOTE_ROWS - 1) * NOTE_PITCH + 7, th.paperInk, 5);
        });
      }
      function drawCork(cards, total) {
        frame(PB, th.floorDark, th.floor);
        for (let i = 0; i < 140; i++) {   // cork grain: the same specks every time
          const px = PB.x + 3 + ((i * 53) % (PB.w - 6)), py = PB.y + 13 + ((i * 29) % (PB.h - 16));
          F(px, py, 1, 1, i % 3 ? th.shadow : th.floorDark);
        }
        F(PB.x + 2, PB.y + 2, PB.w - 4, 10, th.floorDark);
        TX('PULL REQUESTS', PB.x + 6, PB.y + 7.5, th.paper, 6);
        TX(total + ' branch' + (total === 1 ? '' : 'es') + ' | click to expand', PB.x + PB.w - 6, PB.y + 7.5, th.paper, 5, 'right');
        if (!cards.length) { TX(B.active() ? 'no match: clear the filters' : 'no pushed branches yet', PB.x + 8, PB.y + 24, th.paperInk, 5); return; }
        const cap = Math.min(cards.length, CARD_ROWS * 3);
        for (let k = 0; k < cap; k++) {
          const c = cards[k], cx = PB.x + 6 + (k % 3) * (CARD_W + 4), cy = PB.y + 15 + Math.floor(k / 3) * CARD_PITCH;
          F(cx + 1, cy + 1, CARD_W, CARD_H, th.shadow); F(cx, cy, CARD_W, CARD_H, th.paper); F(cx, cy, 2, CARD_H, th[c.tone]);
          F(cx + CARD_W - 9, cy - 1, 3, 3, th.bad); F(cx + CARD_W - 9, cy - 1, 1, 1, th.paper);   // the pin
          if (c.id === shownSel) { F(cx - 1, cy - 1, CARD_W + 2, 1, th.paperInk); F(cx - 1, cy + CARD_H, CARD_W + 2, 1, th.paperInk); F(cx - 1, cy, 1, CARD_H, th.paperInk); F(cx + CARD_W, cy, 1, CARD_H, th.paperInk); }
          TX(c.l1, cx + 5, cy + 4.5, th.paperInk, 5);
          TX(c.l2, cx + 5, cy + 10.5, th.paperInk, 5);
          TX(c.l3, cx + 5, cy + 16.5, th.paperInk, 5);
        }
        if (cap < cards.length) F(PB.x + PB.w - 40, PB.y + PB.h - 6, 38, 5, th.floorDark), TX('+' + (cards.length - cap) + ' more', PB.x + PB.w - 21, PB.y + PB.h - 3.5, th.paper, 5, 'center');
      }
      let shownSel = null;
      function model() {   // the jobs as the filters leave them, with the short strings the wall shows
        const by = { prog: [], block: [], done: [], fail: [] }, cards = [];
        let total = 0;
        api.jobs().forEach(j => {
          if (!B.matches(j)) return;
          total++;
          const role = ['ceo', 'board', 'dev', 'qa', 'research', 'ops'].indexOf(j.role) >= 0 ? j.role : (j.role === 'judge' ? 'board' : 'dev');
          const sid = /^[0-9a-f]{4}$/.test(j.short) ? j.short : String(j.id);
          by[B.bucket(j)].push({ id: j.id, nrole: role, l1: clip(sid + (j.role_source === 'inferred' ? '?' : '') + (j.error ? ' !' : ''), 16), l2: clip(j.summary, 16) });
          if (typeof j.branch === 'string' && j.branch) {
            const [label, cls] = B.pin(j), d = j.result && j.result.diff, lk = B.link(j);
            const diff = d && (d.commits || d.files) ? num(d.files) + 'f +' + num(d.added) + ' -' + num(d.deleted) : '';
            const tests = j.tests ? num(j.tests.passed) + ' ok' + (j.tests.failed ? ' ' + num(j.tests.failed) + ' fail' : '') : '';
            cards.push({ id: j.id, tone: th[STATE_TONE[cls]] ? STATE_TONE[cls] : 'info', l1: clip(j.branch, 27),
              l2: clip(sid + ' ' + label, 27), l3: clip([diff, tests, lk ? (lk.kind === 'pr' ? 'PR' : 'compare') : ''].filter(Boolean).join(' | ') || 'no diff data', 27) });
          }
        });
        return { by, cards, total };
      }
      function rebuild(ctx) {
        const a = ctx.getTransform().a || 1;
        if (a !== scale) { scale = a; oc.width = Math.ceil(800 * a); oc.height = Math.ceil(126 * a); }
        octx.setTransform(1, 0, 0, 1, 0, 0); octx.clearRect(0, 0, oc.width, oc.height); octx.setTransform(a, 0, 0, a, 0, 0);
        shownSel = B.selected();
        const m = model();
        shown = m;
        drawTasks(m.by, m.total); drawCork(m.cards, m.cards.length);
        const n = k => m.by[k].length;
        if (regs.wb) regs.wb.update({ label: 'Task board: ' + m.total + ' jobs, ' + n('prog') + ' in progress, ' + n('block') + ' blocked, ' + n('done') + ' done, ' + n('fail') + ' failed. Press Enter to zoom in and expand it.' });
        if (regs.pb) regs.pb.update({ label: 'Pull request board: ' + m.cards.length + ' branches. Press Enter to zoom in and expand it.' });
      }

      /* ---- the expanded boards ---- */
      function back(id) {   // close the dialog (the camera zooms out), then open the job panel
        if (api.panel.isOpen()) api.panel.close();
        api.openJob(id);
      }
      function bar(el, parent, jobsShown, jobsAll) {
        const f = B.filters(), names = Object.keys(f).filter(k => f[k]).map(k => k + ' = ' + clip(f[k], 40));
        const kids = [];
        if (names.length) {
          kids.push(el('span', { text: 'Filters kept: ' + names.join(', ') + ' (' + jobsShown + ' of ' + jobsAll + ' jobs)' }));
          kids.push(el('button', { type: 'button', text: 'clear filters', on: { click() { B.clear(); expand(shownKind); } } }));
        } else kids.push(el('span', { text: 'No filters: all ' + jobsAll + ' jobs' }));
        const cb = el('input', { type: 'checkbox', id: 'kb-wall-pref', checked: true, on: { change(ev) { api.prefs.set(PREF, !!ev.target.checked); } } });
        kids.push(el('label', {}, [cb, 'Boards on the wall']));
        parent.appendChild(el('div', { className: 'kb-bar' }, kids));
      }
      let shownKind = '';
      function expand(kind) {
        if (api.panel.isOpen()) api.panel.close();   // switching boards: the old dialog's onClose zooms out, the zoom below takes over
        const box = kind === 'wb' ? WB : PB;
        const rect = { x: box.x - 6, y: 0, w: box.w + 12, h: 290 };
        const all = api.jobs().length;
        const open = () => api.panel.open({
          title: kind === 'wb' ? 'Task board' : 'Pull request board',
          onClose() { shownKind = ''; api.camera.reset(); },
          build(body) {
            const el = api.el, m = model();
            bar(el, body, m.total, all);
            if (kind === 'wb') {
              const grid = el('div', { className: 'kb-cols' });
              const jobs = api.jobs().filter(j => B.matches(j));
              COLS.forEach(c => {
                const list = jobs.filter(j => B.bucket(j) === c.key);
                const col = el('div', { className: 'kb-col', role: 'group', 'aria-label': c.title }, [el('h3', {}, [el('span', { text: c.title }), el('span', { text: String(list.length) })])]);
                const ul = el('div', { className: 'kb-list', role: 'list', 'aria-label': c.title + ' jobs' });
                if (!list.length) ul.appendChild(el('div', { className: 'kb-empty', text: B.active() ? 'no match: clear the filters' : 'nothing here' }));
                list.forEach(j => {
                  const role = ['ceo', 'board', 'dev', 'qa', 'research', 'ops'].indexOf(j.role) >= 0 ? j.role : (j.role === 'judge' ? 'board' : 'dev');
                  const bg = th.roles[role] || th.roles.dev, sid = /^[0-9a-f]{4}$/.test(j.short) ? j.short : String(j.id);
                  const why = (j.state === 'finished' && j.error_line ? ' | ' + j.error_line : '') + (j.activity === 'blocked' && j.blocked_last ? ' | blocked: ' + j.blocked_last : '');
                  const btn = el('button', { type: 'button', className: 'kb-note' + (B.selected() === j.id ? ' sel' : ''), style: { background: bg, color: textOn(bg) },
                    title: role + ' ' + sid + ': ' + String(j.summary || '') + why, 'aria-pressed': B.selected() === j.id ? 'true' : 'false',
                    on: { click() { back(j.id); } } },
                    [el('b', { text: sid + (j.role_source === 'inferred' ? '?' : '') + (j.error ? ' !' : '') + ' ' + role }), el('span', { text: clip(j.summary, 100) })]);
                  ul.appendChild(el('div', { role: 'listitem' }, [btn]));
                });
                col.appendChild(ul); grid.appendChild(col);
              });
              body.appendChild(grid);
            } else {
              const grid = el('div', { className: 'kb-cards', role: 'list', 'aria-label': 'Branches' });
              const jobs = api.jobs().filter(j => B.matches(j) && typeof j.branch === 'string' && j.branch);
              if (!jobs.length) grid.appendChild(el('div', { className: 'kb-empty', text: B.active() ? 'no match: clear the filters' : 'no pushed branches yet' }));
              jobs.forEach(j => {
                const [label, cls] = B.pin(j), sid = /^[0-9a-f]{4}$/.test(j.short) ? j.short : String(j.id);
                const kids = [el('div', { className: 'br', text: j.branch }),
                  el('div', { className: 'meta' }, [el('button', { type: 'button', text: sid, title: 'Open job panel', on: { click() { back(j.id); } } }), el('span', { text: label })])];
                const size = B.diff(j), tests = B.tests(j);
                if (size || tests) kids.push(el('div', { className: 'diff', text: [size, tests ? 'tests: ' + tests : ''].filter(Boolean).join(' | ') }));
                const lk = B.link(j);
                if (lk) {
                  if (lk.trusted) {   // a plain DOM anchor: api.el has no "a"; the href passed the page's own github.com check
                    const a = document.createElement('a'); a.className = 'open'; a.textContent = 'Open ' + lk.repo + ' ' + lk.kind;
                    a.href = lk.href; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.title = lk.href + ' (from the job\'s own files)';
                    kids.push(a);
                  } else kids.push(el('span', { className: 'unv', text: 'unverified link to ' + lk.repo, title: lk.href + ' (not a remote of this folder; not linked)' }));
                }
                grid.appendChild(el('div', { className: 'kb-card ' + (STATE_TONE[cls] || 'info'), role: 'listitem' }, kids));
              });
              body.appendChild(grid);
            }
          },
        });
        shownKind = kind;
        const p = open();
        if (p && p.dialog && p.dialog.parentNode) p.dialog.parentNode.classList.add('kb-overlay');
        api.camera.zoomTo(rect, 450);
        return p;
      }

      /* ---- on / off ---- */
      function apply() {
        const want = api.prefs.get(PREF, true) !== false;
        if (want === on) return;
        on = want; dirty = true;
        document.body.classList.toggle('kr-boards-wall', on);
        if (on) {
          if (wallBtn && wallBtn.parentNode) wallBtn.parentNode.removeChild(wallBtn);
          wallBtn = null;
          regs.wb = api.regions.add({ id: 'task-board', x: WB.x, y: WB.y, w: WB.w, h: WB.h, label: 'Task board', onClick() { expand('wb'); } });
          regs.pb = api.regions.add({ id: 'pr-board', x: PB.x, y: PB.y, w: PB.w, h: PB.h, label: 'Pull request board', onClick() { expand('pb'); } });
        } else {
          api.regions.remove('task-board'); api.regions.remove('pr-board'); regs.wb = regs.pb = null;
          if (api.panel.isOpen()) api.panel.close();
          const h = document.querySelector('#wb h2');
          if (h && !wallBtn) {   // the floating boards are back: a way to hang them on the wall again
            wallBtn = api.el('button', { type: 'button', className: 'kb-wallbtn', text: 'put on wall', title: 'Draw the task and pull request boards on the office wall',
              on: { click() { api.prefs.set(PREF, true); } } });
            h.appendChild(wallBtn);
          }
        }
      }
      apply();
      api.on('pref', e => { if (e.key === PREF) apply(); });
      window.addEventListener('resize', () => { dirty = true; });
      drawer = function (ctx) {
        if (!on || document.hidden) return;
        const v = B.version();
        if (dirty || v !== shownVer) { rebuild(ctx); shownVer = v; dirty = false; }
        ctx.drawImage(oc, 0, 0, oc.width, oc.height, 0, 0, 800, 126);
      };
    },
    drawBehind(ctx, t, api) { if (drawer) drawer(ctx); },
  });
})();
