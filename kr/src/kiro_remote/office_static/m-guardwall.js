// kr-order: 110
'use strict';
// kr office module "guardwall": the guard wall of the gallery. A cork board pins each distinct kr-guard block message
// seen in the loaded jobs (result.counts.guard of finished jobs, and the last blocked line of jobs without counts, also
// the ones seen live). The most frequent messages get the notes; a click opens a panel with the message, the hint, the
// count and the jobs. The title strip opens the leaderboard. All job text is untrusted: textContent only, redacted
// and truncated. The wall is still: it only redraws what changed, and does nothing while the tab is hidden.
(function () {
  const ROOM = 'gallery', NAME = 'guardwall', PREF = 'guardwall';
  const COLS = 3, ROWS = 1, SLOTS = COLS * ROWS;
  const MSG_MAX = 200, HINT_MAX = 200, MAX_KEYS = 200, MAX_SEEN = 20, MAX_JOBS_SEEN = 300, MAX_JOBS_LISTED = 12;
  // things that look like a secret are replaced before anything is shown or kept
  const SECRET_WORD = /\b(?:gh[pousr]_|github_pat_|AKIA|ASIA|sk-|xox[abprs]-)[A-Za-z0-9_-]{4,}/g;
  const SECRET_ASSIGN = /\b(pass(?:word)?|passwd|secret|token|api[_-]?key|auth(?:orization)?)(\s*[=:]\s*|\s+)\S+/gi;
  const LONG_TOKEN = /(?=[A-Za-z0-9+/_=-]*\d)[A-Za-z0-9+/_=-]{28,}/g;   // long and with a digit: a key, not a word

  function clean(s, max) {
    let t = typeof s === 'string' ? s : '';
    t = t.replace(/[\u0000-\u001f\u007f-\u009f]+/g, ' ').replace(/\s+/g, ' ').trim();
    t = t.replace(SECRET_WORD, '[hidden]').replace(SECRET_ASSIGN, (m, k) => k + '=[hidden]').replace(LONG_TOKEN, '[hidden]');
    return t.length > max ? t.slice(0, max - 1) + '\u2026' : t;
  }
  // wraps text to at most `lines` lines of `cols` characters, ending with an ellipsis when it does not fit
  function wrap(text, cols, lines) {
    const out = [], words = text.split(' ');
    let cur = '', i = 0;
    for (; i < words.length && out.length < lines; i++) {
      let w = words[i];
      if (w.length > cols) w = w.slice(0, cols);
      if (!cur) cur = w;
      else if (cur.length + 1 + w.length <= cols) cur += ' ' + w;
      else { out.push(cur); cur = w; }
    }
    if (out.length < lines && cur) { out.push(cur); cur = ''; i = words.length; }
    if (i < words.length || cur) {
      const last = out.length ? out.length - 1 : 0, l = out[last] || '';
      out[last] = (l.length > cols - 1 ? l.slice(0, cols - 1) : l) + '\u2026';
    }
    return out;
  }
  let paint = null, visible = null;   // set by init
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);

  // ?demo=1 only: whole-log guard counts for a few finished demo jobs, so the wall has something to show without AWS.
  // The demo api copies the demo jobs at each poll, so this runs before the first poll and changes data only.
  function demoFixtures() {
    const jobs = window.krDemo && Array.isArray(window.krDemo.jobs) ? window.krDemo.jobs : [];
    const PUSH = 'git push to main is not allowed', PUSH_HINT = 'push your own agent/ branch with git push -u origin <branch>';
    const ALIAS = 'git config alias is not allowed', ALIAS_HINT = 'run the full command instead of an alias';
    const fixtures = {
      '77d5': [{ msg: PUSH, hint: PUSH_HINT, count: 3 }, { msg: ALIAS, hint: ALIAS_HINT, count: 1 }],
      '88e8': [{ msg: ALIAS, hint: ALIAS_HINT, count: 2 }, { msg: 'rm -rf on a system directory is not allowed', hint: 'delete only files inside the workspace', count: 1 }],
      'bb22': [{ msg: PUSH, hint: PUSH_HINT, count: 2 }, { msg: 'eval is not allowed', hint: 'run ssh-agent -s without eval', count: 4 }, { msg: 'a force push is not allowed', hint: 'push a new commit instead', count: 1 }],
      'dd44': [{ msg: 'aws ec2 authorize-security-group-ingress is not allowed', hint: 'cloud resources are changed by a person, not by a job', count: 1 }],
    };
    jobs.forEach(j => {
      const g = fixtures[j.short];
      if (!g || (j.result && j.result.counts)) return;
      j.result = Object.assign({}, j.result || {}, { counts: { tools: j.tools, subagents: j.subagents, blocked: g.reduce((n, x) => n + x.count, 0), guard: g, truncated: false } });
    });
  }

  krOffice.register({
    name: NAME,
    init(api) {
      if (api.demo.active) demoFixtures();
      const room = api.rooms.get(ROOM);
      // the wall takes the upper part of the gallery; the strip below stays free for the replay module
      const BX = room.x + 4, BY = room.y + 4, BW = room.w - 8, BH = 47, HEAD = 9;   // the wall ends at room y + 52: the replay badge starts at room y + 55
      const NW = 54, NH = 34, GX = Math.floor((BW - 6 - COLS * NW) / (COLS - 1)), NX0 = BX + 3, NY0 = BY + HEAD + 2, GY = 3;
      const C = api.theme;
      const seen = new Map();   // job id -> Set of blocked_last texts seen live (for jobs without whole-log counts)
      let entries = [], total = 0, signature = '', regs = [], hover = -2, on = api.prefs.get(PREF, true) !== false, shown = [];

      api.css('.gw-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:6px}'
        + '.gw-list button,.gw-jobs button{font:inherit;text-align:left;cursor:pointer;color:inherit;background:transparent;border:1px solid ' + C.panelEdge + ';border-radius:3px;padding:4px 6px;width:100%}'
        + '.gw-list button:hover,.gw-list button:focus-visible,.gw-jobs button:hover,.gw-jobs button:focus-visible{border-color:' + C.accent + ';outline:none}'
        + '.gw-n{color:' + C.blocked + ';font-weight:bold;margin-right:6px}.gw-hint{color:' + C.muted + ';display:block;margin-top:2px}'
        + '.gw-msg{font-family:ui-monospace,Menlo,Consolas,monospace;word-break:break-word;background:#00000040;padding:6px;border-radius:3px;margin:0 0 8px}'
        + '.gw-jobs{list-style:none;margin:6px 0 0;padding:0;display:flex;flex-direction:column;gap:4px}');

      function collect() {   // the distinct messages of every loaded job, most frequent first
        const map = new Map(), jobs = api.jobs();
        const add = (msg, hint, count, job) => {
          if (!msg) return;
          const key = msg.toLowerCase();
          let e = map.get(key);
          if (!e) { if (map.size >= MAX_KEYS) return; e = { msg, hint: '', count: 0, jobs: new Map() }; map.set(key, e); }
          if (!e.hint && hint) e.hint = hint;
          e.count += count; e.jobs.set(job.id, (e.jobs.get(job.id) || 0) + count);
        };
        jobs.forEach(j => {
          const cnt = j.result && j.result.counts;
          if (cnt && Array.isArray(cnt.guard)) {   // the whole log of a finished job
            cnt.guard.forEach(g => { if (g && typeof g === 'object') add(clean(g.msg, MSG_MAX), clean(g.hint, HINT_MAX), Math.max(1, Math.min(g.count | 0, 100000)), j); });
            return;
          }
          const set = seen.get(j.id) || new Set();
          if (typeof j.blocked_last === 'string' && j.blocked_last && set.size < MAX_SEEN) set.add(clean(j.blocked_last, MSG_MAX));
          if (set.size) { if (!seen.has(j.id) && seen.size < MAX_JOBS_SEEN) seen.set(j.id, set); set.forEach(m => add(m, '', 1, j)); }
        });
        const list = Array.from(map.values());
        list.sort((a, b) => b.count - a.count || (a.msg < b.msg ? -1 : a.msg > b.msg ? 1 : 0));
        list.forEach(e => { e.lines = wrap(e.msg, 15, 3); });
        return list;
      }
      function jobLabel(job) {
        return job.short + (job.summary ? ': ' + clean(String(job.summary), 60) : '');
      }
      let curPanel = null;
      function openNote(e) {
        curPanel = api.panel.open({
          title: 'Guard block x' + e.count,
          build(el) {
            el.appendChild(api.el('p', { className: 'gw-msg', text: e.msg }));
            el.appendChild(api.el('p', { text: e.hint ? 'Hint: ' + e.hint : 'No hint was recorded for this block.' }));
            el.appendChild(api.el('p', { text: 'Blocked ' + plural(e.count, 'time', 'times') + ' in ' + plural(e.jobs.size, 'job', 'jobs') + '.' }));
            const ul = api.el('ul', { className: 'gw-jobs' });
            let n = 0;
            e.jobs.forEach((c, id) => {
              if (n++ >= MAX_JOBS_LISTED) return;
              const job = api.job(id);
              if (!job) return;
              ul.appendChild(api.el('li', {}, [api.el('button', { type: 'button', text: jobLabel(job) + ' (x' + c + ')',
                'aria-label': 'Open job ' + job.short, on: { click: () => { openJobFrom(id); } } })]));
            });
            if (e.jobs.size > MAX_JOBS_LISTED) ul.appendChild(api.el('li', { text: '... and ' + (e.jobs.size - MAX_JOBS_LISTED) + ' more jobs' }));
            el.appendChild(ul);
          },
        });
      }
      function openJobFrom(id) { if (curPanel) curPanel.close(); api.openJob(id); }

      function openBoard() {
        curPanel = api.panel.open({
          title: 'Guard wall: most frequent blocks',
          build(el) {
            if (!entries.length) { el.appendChild(api.el('p', { text: 'No guard block in the loaded jobs.' })); return; }
            el.appendChild(api.el('p', { text: plural(entries.length, 'distinct message', 'distinct messages') + ', ' + plural(total, 'block', 'blocks') + ' in the loaded jobs. Click one for its jobs.' }));
            const ol = api.el('ol', { className: 'gw-list' });
            entries.slice(0, 20).forEach(e => {
              const kids = [api.el('span', { className: 'gw-n', text: 'x' + e.count }), api.el('span', { text: e.msg })];
              if (e.hint) kids.push(api.el('span', { className: 'gw-hint', text: 'Hint: ' + e.hint }));
              ol.appendChild(api.el('li', {}, [api.el('button', { type: 'button', 'aria-label': 'Guard block ' + e.count + ' times: ' + e.msg.slice(0, 80),
                on: { click: () => { openNote(e); } } }, kids)]));
            });
            el.appendChild(ol);
          },
        });
      }

      function rebuildRegions() {
        regs.forEach(r => r.remove()); regs = []; shown = entries.slice(0, SLOTS);
        if (!on) return;
        regs.push(api.regions.add({ id: 'board', x: BX, y: BY, w: BW, h: HEAD, z: 2, cursor: 'pointer',
          label: 'Guard wall leaderboard: ' + plural(entries.length, 'distinct block message', 'distinct block messages'),
          onClick: () => openBoard(), onHover: h => { hover = h ? -1 : -2; } }));
        shown.forEach((e, i) => {
          const c = i % COLS, r = (i / COLS) | 0;
          regs.push(api.regions.add({ id: 'note-' + i, x: NX0 + c * (NW + GX), y: NY0 + r * (NH + GY), w: NW, h: NH, z: 1, cursor: 'pointer',
            label: 'Guard block, ' + plural(e.count, 'time', 'times') + ': ' + e.msg.slice(0, 80),
            onClick: () => { openNote(e); }, onHover: h => { hover = h ? i : -2; } }));
        });
      }
      function update() {
        entries = collect(); total = 0; entries.forEach(e => { total += e.count; });
        const sig = on + '|' + entries.slice(0, SLOTS).map(e => e.msg + '#' + e.count).join('|') + '|' + entries.length + '|' + total;
        if (sig === signature) return;
        signature = sig; rebuildRegions();
      }
      api.on('tick', update);
      api.on('job:blocked', update);
      api.on('pref', e => { if (e.key === PREF) { on = e.value !== false; signature = ''; update(); } });
      update();

      paint = function () {
        // frame of dark wood, cork, a title strip
        api.rect(BX - 1, BY - 1, BW + 2, BH + 2, C.floorDark);
        api.rect(BX, BY, BW, BH, C.floor);
        api.rect(BX, BY, BW, HEAD, C.wallDark);
        api.text('GUARD WALL', BX + 4, BY + HEAD / 2 + 0.5, C.accent, 5, 'left');
        const more = entries.length - shown.length;   // the notes that did not fit are counted in the title strip, never drawn over a note
        const tail = (total ? plural(total, 'block', 'blocks') : 'no blocks') + (more > 0 ? '  +' + more + ' more' : '');
        api.text(tail, BX + BW - 4, BY + HEAD / 2 + 0.5, hover === -1 ? C.accent : C.ink, 5, 'right');
        for (let y = BY + HEAD + 2; y < BY + BH; y += 4) for (let x = BX + 2 + ((y >> 2) & 1) * 2; x < BX + BW; x += 8) api.rect(x, y, 1, 1, C.floorDark);   // cork speckle
        if (!shown.length) { api.text('nothing blocked yet', BX + BW / 2, BY + HEAD + (BH - HEAD) / 2, C.wallDark, 5, 'center'); return; }
        shown.forEach((e, i) => {
          const c = i % COLS, r = (i / COLS) | 0, x = NX0 + c * (NW + GX), y = NY0 + r * (NH + GY) + (i & 1);
          api.rect(x + 1, y + 1, NW, NH, C.shadow);
          api.rect(x, y, NW, NH, C.paper);
          api.rect(x, y, NW, 1, hover === i ? C.accent : C.paper); api.rect(x, y + NH - 1, NW, 1, hover === i ? C.accent : C.paper);
          if (hover === i) { api.rect(x, y, 1, NH, C.accent); api.rect(x + NW - 1, y, 1, NH, C.accent); }
          api.rect(x, y + 1, 2, NH - 2, C.blocked);   // coloured edge, so a note is not only paper
          api.rect(x + NW / 2 - 1, y + 1, 3, 3, C.bad);   // pin
          api.text('x' + e.count, x + NW - 3, y + 7, C.blocked, 5, 'right');
          for (let k = 0; k < e.lines.length; k++) api.text(e.lines[k], x + 5, y + 13 + k * 6, C.paperInk, 5, 'left');
        });
      };
      visible = () => on && !document.hidden;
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
    drawBehind(ctx, t, api) {
      if (paint && visible()) paint();
    },
  });
})();
