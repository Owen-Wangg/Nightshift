// kr-order: 10
'use strict';
// kr office module "boards": the pull request corkboard (the newest branches) is a wall-mounted prop on the back wall of the
// QA lab. A click, or Enter on the hidden button, zooms the camera into the board and opens an expanded version in a dialog:
// every branch, the page's filters kept, a click on a card's job id opens the job panel. Hover or focus draws the highlight
// and the tooltip of the clickable area. All job text is untrusted: canvas text and textContent only.
(function () {
  // One prop on the QA lab wall (the lab spans x 480..800, its wall y 40..~100): the coffee machine stands at x 486..516 and the
  // lab's desks start below y 94, so the board sits between them. The "QA LAB" sign is to the right of it.
  const PB = { x: 536, y: 44, w: 178, h: 46 };
  const AREA = { x: 532, y: 40, w: 186, h: 56 };   // the offscreen picture of the board
  const PR_ROWS = 3;
  const STATE_TONE = { 's-done': 'good', 's-fail': 'bad', 's-block': 'blocked', 's-prog': 'info' };
  const FONT = 'ui-monospace, Menlo, Consolas, monospace';
  const CSS = '.kro-overlay.kb-overlay { background: transparent; align-items: flex-end; pointer-events: none; }'
    + '.kro-overlay.kb-overlay .kro-dialog { pointer-events: auto; width: min(1180px, 96vw); max-height: 46vh; margin-bottom: 8px; }'
    + '.kb-bar { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; margin-bottom: 8px; font-size: 13px; color: #b9acc7; }'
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
    + '.kb-empty { color: #9d8fb0; font-size: 13px; }';
  const clip = (s, n) => { s = String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };
  let drawer = null;
  krOffice.register({
    name: 'boards',
    init(api) {
      const th = api.theme, B = api.boards;
      if (!B) return;   // an office.js without the board data
      let dirty = true, shownVer = -1, scale = 0, region = null;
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
      function model() {   // the branches of the jobs the filters leave, newest first
        const cards = [];
        api.jobs().forEach(j => {
          if (!B.matches(j) || typeof j.branch !== 'string' || !j.branch) return;
          const cls = B.pin(j)[1];
          cards.push({ id: j.id, tone: th[STATE_TONE[cls]] ? STATE_TONE[cls] : 'info', branch: j.branch, l1: clip(j.branch, 40) });
        });
        cards.sort((x, y) => (x.id < y.id ? 1 : x.id > y.id ? -1 : 0));   // job ids start with the start time
        return { cards };
      }
      function rebuild(ctx) {
        const a = ctx.getTransform().a || 1;
        if (a !== scale) { scale = a; oc.width = Math.ceil(AREA.w * a); oc.height = Math.ceil(AREA.h * a); }
        octx.setTransform(1, 0, 0, 1, 0, 0); octx.clearRect(0, 0, oc.width, oc.height); octx.setTransform(a, 0, 0, a, 0, 0);
        shownSel = B.selected();
        const m = model();
        drawCork(m.cards, m.cards.length);
        const f = B.active() ? ' (filtered)' : '';
        if (region) region.update({ label: 'Pull request board' + f + ': ' + m.cards.length + ' branches' + (m.cards.length ? ', newest ' + clip(m.cards[0].branch, 28) : '') + '. Press Enter to expand.' });
      }

      /* ---- the expanded board ---- */
      function back(id) {   // close the dialog (the camera zooms out), then open the job panel
        if (api.panel.isOpen()) api.panel.close();
        api.openJob(id);
      }
      function bar(el, parent, jobsShown, jobsAll) {
        const f = B.filters(), names = Object.keys(f).filter(k => f[k]).map(k => k + ' = ' + clip(f[k], 40));
        const kids = [];
        if (names.length) {
          kids.push(el('span', { text: 'Filters kept: ' + names.join(', ') + ' (' + jobsShown + ' of ' + jobsAll + ' jobs)' }));
          kids.push(el('button', { type: 'button', text: 'clear filters', on: { click() { B.clear(); expand(); } } }));
        } else kids.push(el('span', { text: 'No filters: all ' + jobsAll + ' jobs' }));
        parent.appendChild(el('div', { className: 'kb-bar' }, kids));
      }
      function expand() {
        if (api.panel.isOpen()) api.panel.close();   // reopening: the old dialog's onClose zooms out, the zoom below takes over
        const rect = { x: PB.x - 60, y: PB.y - 6, w: PB.w + 120, h: 150 };   // the board in the top of the view: the dialog covers the bottom
        const all = api.jobs().length;
        const p = api.panel.open({
          title: 'Pull request board',
          onClose() { api.camera.reset(); },
          build(body) {
            const el = api.el;
            const grid = el('div', { className: 'kb-cards', role: 'list', 'aria-label': 'Branches' });
            const jobs = api.jobs().filter(j => B.matches(j) && typeof j.branch === 'string' && j.branch);
            bar(el, body, jobs.length, all);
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
          },
        });
        if (p && p.dialog && p.dialog.parentNode) p.dialog.parentNode.classList.add('kb-overlay');
        api.camera.zoomTo(rect, 450);
        return p;
      }

      region = api.regions.add({ id: 'pr-board', x: PB.x, y: PB.y, w: PB.w, h: PB.h, label: 'Pull request board', onClick() { expand(); } });
      window.addEventListener('resize', () => { dirty = true; });
      drawer = function (ctx) {
        if (document.hidden) return;
        const v = B.version();
        if (dirty || v !== shownVer) { rebuild(ctx); shownVer = v; dirty = false; }
        ctx.drawImage(oc, 0, 0, oc.width, oc.height, AREA.x, AREA.y, AREA.w, AREA.h);
      };
    },
    drawBehind(ctx, t, api) { if (drawer) drawer(ctx); },
  });
})();
