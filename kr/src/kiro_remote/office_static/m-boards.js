// kr-order: 10
'use strict';
// kr office module "boards": the task whiteboard (counts per column) and the pull request corkboard (the newest branches) are
// small wall-mounted props on the back wall of the QA lab. A click, or Enter on the hidden button, zooms the camera into a
// board and opens an expanded version in a dialog: every job, the page's filters kept, a click on a note or card opens the job
// panel. The page's own DOM boards (#wb, #pr) stay as the data source and the fallback: the pref "boards" (default on) hides
// them while the wall props are drawn, and off brings them back (above the office, see index.html). Hover or focus draws the
// highlight and the tooltip of every clickable area. All job text is untrusted: canvas text and textContent only.
(function () {
  // Two props on the QA lab wall (the lab spans x 480..800, its wall y 40..~100): the coffee machine stands at x 486..516 and the
  // lab's desks start below y 94, so the props sit between them. The "QA LAB" sign moved to the right of the boards.
  const PB = { x: 528, y: 44, w: 90, h: 46 }, WB = { x: 632, y: 44, w: 90, h: 46 };
  const AREA = { x: 524, y: 40, w: 202, h: 56 };   // the offscreen picture of both props
  const PR_ROWS = 3;
  const PREF = 'boards';
  const COLS = [
    { key: 'prog', title: 'In progress', short: 'active', tone: 'info' }, { key: 'block', title: 'Blocked', short: 'blocked', tone: 'blocked' },
    { key: 'done', title: 'Done', short: 'done', tone: 'good' }, { key: 'fail', title: 'Failed', short: 'failed', tone: 'bad' },
  ];
  const STATE_TONE = { 's-done': 'good', 's-fail': 'bad', 's-block': 'blocked', 's-prog': 'info' };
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

  let drawer = null;
  krOffice.register({
    name: 'boards',
    init(api) {
      const th = api.theme, B = api.boards;
      if (!B) return;   // an office.js without the board data: the floating boards stay
      const inkOn = {};
      const textOn = bg => inkOn[bg] || (inkOn[bg] = contrast(bg, '#ffffff') >= contrast(bg, th.paperInk) ? '#ffffff' : th.paperInk);
      let on = false, dirty = true, shownVer = -1, scale = 0, wallBtn = null;
      const regs = {};
      const oc = document.createElement('canvas');
      const octx = oc.getContext('2d');
      api.css(CSS);

      /* ---- the drawing: into an offscreen canvas, only when the data, the selection, the filters or the scale changed ---- */
      const F = (x, y, w, h, c) => { octx.fillStyle = c; octx.fillRect(x, y, w, h); };
      const TX = (str, x, y, c, size, align) => {
        octx.font = 'bold ' + size + 'px ' + FONT; octx.textAlign = align || 'left'; octx.textBaseline = 'middle'; octx.fillStyle = c; octx.fillText(str, x, y);
      };
      let shownSel = null;
      const frame = (b, wood, face) => { F(b.x, b.y + 2, b.w, b.h, th.shadow); F(b.x, b.y, b.w, b.h, wood); F(b.x + 1, b.y + 1, b.w - 2, b.h - 2, face); };
      function drawTasks(by, total, n) {
        const filt = B.active(), ox = WB.x - AREA.x, oy = WB.y - AREA.y, b = { x: ox, y: oy, w: WB.w, h: WB.h };
        frame(b, th.floorDark, th.paper);
        F(b.x + 1, b.y + 1, b.w - 2, 9, th.shadow);
        TX('TASKS', b.x + 4, b.y + 5.5, th.paperInk, 5.5);
        TX(total + ' loaded', b.x + b.w - 4, b.y + 5.5, th.paperInk, 4.5, 'right');
        const colW = (b.w - 2) / 4;
        COLS.forEach((c, i) => {
          const x0 = Math.round(b.x + 1 + i * colW), w = Math.round(b.x + 1 + (i + 1) * colW) - x0;
          if (i) F(x0, b.y + 11, 1, b.h - 20, th.shadow);
          F(x0 + 2, b.y + 12, w - 4, 2, th[c.tone]);
          TX(String(n[c.key]), x0 + w / 2, b.y + 22, th.paperInk, 10, 'center');
          TX(c.short, x0 + w / 2, b.y + 31, th.paperInk, 4.5, 'center');
        });
        TX(filt ? 'filtered' : 'click to expand', b.x + b.w / 2, b.y + b.h - 6, th.paperInk, 4, 'center');
      }
      function drawCork(cards, total) {
        const ox = PB.x - AREA.x, oy = PB.y - AREA.y, b = { x: ox, y: oy, w: PB.w, h: PB.h };
        frame(b, th.floorDark, th.floor);
        for (let i = 0; i < 60; i++) {   // cork grain: the same specks every time
          const px = b.x + 2 + ((i * 53) % (b.w - 4)), py = b.y + 11 + ((i * 29) % (b.h - 13));
          F(px, py, 1, 1, i % 3 ? th.shadow : th.floorDark);
        }
        F(b.x + 1, b.y + 1, b.w - 2, 9, th.floorDark);
        TX('PULL REQUESTS', b.x + 4, b.y + 5.5, th.paper, 4.5);
        TX(String(total), b.x + b.w - 4, b.y + 5.5, th.paper, 5, 'right');
        if (!cards.length) { TX(B.active() ? 'no match' : 'no branches yet', b.x + b.w / 2, b.y + 24, th.paperInk, 5, 'center'); return; }
        const cap = Math.min(cards.length, PR_ROWS);
        for (let k = 0; k < cap; k++) {
          const c = cards[k], cx = b.x + 4, cy = b.y + 13 + k * 10, cw = b.w - 8;
          F(cx + 1, cy + 1, cw, 9, th.shadow); F(cx, cy, cw, 9, th.paper); F(cx, cy, 2, 9, th[c.tone]);
          F(cx + cw - 4, cy - 1, 2, 2, th.bad);   // the pin
          if (c.id === shownSel) { F(cx - 1, cy - 1, cw + 2, 1, th.paperInk); F(cx - 1, cy + 9, cw + 2, 1, th.paperInk); }
          TX(c.l1, cx + 4, cy + 4.5, th.paperInk, 4.5);
        }
      }
      function model() {   // the jobs as the filters leave them: the counts per column and the branches, newest first
        const by = { prog: [], block: [], done: [], fail: [] }, cards = [];
        let total = 0;
        api.jobs().forEach(j => {
          if (!B.matches(j)) return;
          total++;
          by[B.bucket(j)].push({ id: j.id });
          if (typeof j.branch === 'string' && j.branch) {
            const cls = B.pin(j)[1];
            cards.push({ id: j.id, tone: th[STATE_TONE[cls]] ? STATE_TONE[cls] : 'info', branch: j.branch, l1: clip(j.branch, 22) });
          }
        });
        cards.sort((x, y) => (x.id < y.id ? 1 : x.id > y.id ? -1 : 0));   // job ids start with the start time
        const sc = B.counts(api.jobs().filter(j => B.matches(j)));   // the page's one count: the header and the tab title use it too
        return { by, cards, total, n: { prog: sc.running + sc.stale, block: sc.blocked, done: sc.done, fail: sc.failed } };
      }
      function rebuild(ctx) {
        const a = ctx.getTransform().a || 1;
        if (a !== scale) { scale = a; oc.width = Math.ceil(AREA.w * a); oc.height = Math.ceil(AREA.h * a); }
        octx.setTransform(1, 0, 0, 1, 0, 0); octx.clearRect(0, 0, oc.width, oc.height); octx.setTransform(a, 0, 0, a, 0, 0);
        shownSel = B.selected();
        const m = model();
        drawTasks(m.by, m.total, m.n); drawCork(m.cards, m.cards.length);
        const n = k => m.n[k], f = B.active() ? ' (filtered)' : '';
        if (regs.wb) regs.wb.update({ label: 'Task board' + f + ': ' + m.total + ' jobs loaded, ' + n('prog') + ' in progress, ' + n('block') + ' blocked, ' + n('done') + ' done, ' + n('fail') + ' failed. Press Enter to expand.' });
        if (regs.pb) regs.pb.update({ label: 'Pull request board' + f + ': ' + m.cards.length + ' branches' + (m.cards.length ? ', newest ' + clip(m.cards[0].branch, 28) : '') + '. Press Enter to expand.' });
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
        const rect = { x: box.x - 60, y: box.y - 6, w: box.w + 120, h: 150 };   // the prop in the top of the view: the dialog covers the bottom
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
                    [el('b', { text: sid + (j.error ? ' !' : '') + ' ' + role }), el('span', { text: clip(j.summary, 100) })]);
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
        ctx.drawImage(oc, 0, 0, oc.width, oc.height, AREA.x, AREA.y, AREA.w, AREA.h);
      };
    },
    drawBehind(ctx, t, api) { if (drawer) drawer(ctx); },
  });
})();
