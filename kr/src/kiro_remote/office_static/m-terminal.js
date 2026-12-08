// kr-order: 270
'use strict';
// kr office module "terminal": a read-only terminal panel that follows one job's live log.
// A "terminal" button in the filter bar opens a dialog (api.panel) with a monospace view that reads
// /api/jobs/ID/log with the offset the last reply gave, understands ANSI colours (SGR) and keeps the last
// MAX_LINES lines. Auto-scroll sticks to the bottom until you scroll up, "pause" freezes the view (the log keeps
// loading), the search box marks matches and steps through them. No input is sent anywhere: the keyboard
// only goes to the search box, nothing is written to the job or to the server.
// Job text is untrusted: it only reaches the page as text nodes. No dependency: the ANSI parser is below.
(function () {
  const NAME = 'terminal';
  const MAX_LINES = 2000, MAX_LINE_CHARS = 2000, POLL_MS = 1500, MAX_HITS = 500;
  const ESC = '\u001b';
  // The server shows control characters as a literal \u001b (office.py clean_text); both forms are read.
  const LITERAL_ESC = /\\u001b(?=\[)/g;
  const CSI = /\u001b\[([0-9;:?<=>]*)([ -/]*)([@-~])/g;
  const OTHER_ESC = /\u001b[^[]?/g;

  /* ---------------------------------------------------------------- pure helpers (also used by the tests) */
  const decodeEsc = s => String(s).replace(LITERAL_ESC, ESC);

  // st: { fg, bg, b, d, i, u } carried from line to line. Returns segments { t, k } (k: a class list or '').
  function classes(st) {
    const k = [];
    if (st.fg !== null) k.push('f' + st.fg);
    if (st.bg !== null) k.push('g' + st.bg);
    if (st.b) k.push('b');
    if (st.d) k.push('d');
    if (st.i) k.push('i');
    if (st.u) k.push('u');
    return k.join(' ');
  }
  function newState() { return { fg: null, bg: null, b: false, d: false, i: false, u: false }; }
  function sgr(st, params) {
    const p = params === '' ? [0] : params.split(/[;:]/).map(x => (x === '' ? 0 : Number(x)));
    for (let n = 0; n < p.length; n++) {
      const c = p[n];
      if (c === 0) Object.assign(st, newState());
      else if (c === 1) st.b = true;
      else if (c === 2) st.d = true;
      else if (c === 3) st.i = true;
      else if (c === 4) st.u = true;
      else if (c === 22) { st.b = false; st.d = false; }
      else if (c === 23) st.i = false;
      else if (c === 24) st.u = false;
      else if (c >= 30 && c <= 37) st.fg = c - 30;
      else if (c >= 90 && c <= 97) st.fg = c - 90 + 8;
      else if (c >= 40 && c <= 47) st.bg = c - 40;
      else if (c >= 100 && c <= 107) st.bg = c - 100 + 8;
      else if (c === 39) st.fg = null;
      else if (c === 49) st.bg = null;
      else if (c === 38 || c === 48) {   // 256 colour and true colour: the first 16 map to the palette, others are skipped
        const kind = p[n + 1];
        if (kind === 5) { const v = p[n + 2]; if (v >= 0 && v < 16) { if (c === 38) st.fg = v; else st.bg = v; } n += 2; }
        else if (kind === 2) n += 4;
        else n += 1;
      }
    }
  }
  function parseLine(raw, st) {
    let line = decodeEsc(raw).slice(0, MAX_LINE_CHARS);
    const cr = line.lastIndexOf('\r');   // a progress bar redraws its line: keep the last state of it
    if (cr >= 0) line = line.slice(cr + 1);
    const segs = [];
    let pos = 0, m;
    CSI.lastIndex = 0;
    const push = text => {
      const t = text.replace(OTHER_ESC, '');
      if (t) segs.push({ t, k: classes(st) });
    };
    while ((m = CSI.exec(line))) {
      push(line.slice(pos, m.index));
      if (m[3] === 'm' && !m[2] && !/[?<=>]/.test(m[1])) sgr(st, m[1]);
      pos = CSI.lastIndex;
    }
    push(line.slice(pos));
    return segs;
  }

  // Splits a new chunk onto the unfinished line of the last one. Returns { lines, partial }.
  function splitChunk(partial, text, done) {
    const parts = (partial + text).split('\n');
    let rest = parts.pop();
    const lines = parts.map(l => (l.endsWith('\r') ? l.slice(0, -1) : l));
    if (done && rest !== '') { lines.push(rest); rest = ''; }
    return { lines, partial: rest };
  }

  // Offsets of a case-insensitive search inside the plain text of one line.
  function findHits(text, query) {
    const out = [];
    if (!query) return out;
    const hay = text.toLowerCase(), q = query.toLowerCase();
    for (let i = hay.indexOf(q); i >= 0 && out.length < MAX_HITS; i = hay.indexOf(q, i + q.length)) out.push(i);
    return out;
  }
  // Cuts segments at the hits: [{ t, k, hit: index of the hit or -1 }]
  function markSegments(segs, hits, qlen, firstHit) {
    if (!hits.length) return segs.map(s => ({ t: s.t, k: s.k, hit: -1 }));
    const out = [];
    let at = 0, h = 0;
    segs.forEach(s => {
      let from = 0;
      while (from < s.t.length) {
        const end = at + s.t.length;
        while (h < hits.length && hits[h] + qlen <= at) h++;
        if (h < hits.length && hits[h] < end) {
          const a = Math.max(hits[h], at) - at, b = Math.min(hits[h] + qlen, end) - at;
          if (a > from) out.push({ t: s.t.slice(from, a), k: s.k, hit: -1 });
          out.push({ t: s.t.slice(a, b), k: s.k, hit: firstHit + h });
          from = b;
          if (hits[h] + qlen <= at + b) h++;
        } else { out.push({ t: s.t.slice(from), k: s.k, hit: -1 }); from = s.t.length; }
      }
      at += s.t.length;
    });
    return out;
  }
  function jobLabel(j) {
    const sum = String(j.summary || j.task || '').replace(/\s+/g, ' ').slice(0, 40);
    return (j.short || String(j.id).slice(-4)) + ' ' + (j.state === 'finished' ? (j.exit_code === 0 ? 'done' : 'failed') : j.state) + (sum ? ' ' + sum : '');
  }

  /* ---------------------------------------------------------------- the module */
  const mod = {
    name: NAME,
    testing: { decodeEsc, parseLine, newState, splitChunk, findHits, markSegments, jobLabel, MAX_LINES },
    init(api) {
      const th = api.theme;
      const pal = [th.paperInk, th.bad, th.good, th.warn, th.info, th.blocked, th.glass, th.ink,
        th.stale, th.bad, th.good, th.accent, th.info, th.blocked, th.glass, th.paper];
      let css = '.kro-term { display: flex; flex-direction: column; gap: 6px; min-width: 0; }' +
        '.kro-term .bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; }' +
        '.kro-term select { max-width: 22em; }' +
        '.kro-term input[type=search] { width: 11em; }' +
        '.kro-term .out { margin: 0; height: min(52vh, 420px); overflow: auto; background: #0e0b12; color: ' + th.ink + ';' +
        ' border: 1px solid ' + th.panelEdge + '; padding: 6px; font: 12px/1.35 ui-monospace, Menlo, Consolas, monospace; }' +
        '.kro-term .out:focus-visible { outline: 2px solid ' + th.accent + '; }' +
        '.kro-term .ln { white-space: pre-wrap; overflow-wrap: anywhere; min-height: 1.35em; }' +
        '.kro-term .st { font-size: 11px; color: ' + th.muted + '; min-height: 1.4em; }' +
        '.kro-term .b { font-weight: bold; } .kro-term .d { opacity: .7; } .kro-term .i { font-style: italic; } .kro-term .u { text-decoration: underline; }' +
        '.kro-term .out .hit { background: ' + th.warn + '; color: ' + th.paperInk + '; }' +
        '.kro-term .out .hit.cur { background: ' + th.accent + '; outline: 1px solid ' + th.ink + '; }' +
        '.kro-term button[aria-pressed="true"] { background: #55426a; border-color: ' + th.accent + '; }';
      pal.forEach((c, n) => { css += '.kro-term .f' + n + ' { color: ' + c + '; } .kro-term .g' + n + ' { background: ' + c + '; }'; });
      api.css(css);

      const token = ((document.querySelector('meta[name="kr-token"]') || {}).content || '');
      const get = path => {
        if (api.demo && api.demo.active && window.krDemo) return window.krDemo.api(path);
        const headers = token.startsWith('__KR_') ? {} : { 'X-Kr-Token': token };
        return fetch(path, { headers, cache: 'no-store', signal: AbortSignal.timeout(20000) })
          .then(r => (r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status))));
      };

      const btn = api.el('button', { id: 'bTerminal', type: 'button', text: 'terminal',
        title: 'A read-only terminal that follows a job\'s live log (nothing is typed or sent)' });
      const anchor = document.getElementById('bNotify'), bar = document.getElementById('filters');
      if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(btn, anchor); else if (bar) bar.appendChild(btn);

      let session = null;   // the open terminal, or null
      function pickJob(want) {
        const jobs = api.jobs();
        if (want && jobs.some(j => j.id === want)) return want;
        const live = jobs.find(j => j.state !== 'finished' && j.state !== 'stale');
        return (live || jobs[0] || {}).id || null;
      }

      function open() {
        const s = session = { id: null, off: -1, lines: [], partial: '', done: false, paused: false, stick: true, gen: 0, timer: 0,
          query: '', cur: -1, hits: 0, dirty: true, newWhilePaused: 0, error: '', busy: false, closed: false };
        api.panel.open({
          title: 'Terminal (read-only)',
          onClose() { s.closed = true; clearTimeout(s.timer); if (session === s) session = null; },
          build(el) { build(el, s); },
        });
      }

      function build(el, s) {
        el.className += ' kro-term';
        const sel = api.el('select', { 'aria-label': 'Job to follow' });
        const out = api.el('pre', { className: 'out', tabindex: '0', role: 'log', 'aria-label': 'Job log (read-only)' });
        const status = api.el('div', { className: 'st', role: 'status', 'aria-live': 'off' });
        const pause = api.el('button', { type: 'button', text: 'pause', 'aria-pressed': 'false', title: 'Freeze the view; the log keeps loading' });
        const search = api.el('input', { type: 'search', placeholder: 'search', 'aria-label': 'Search the log', maxlength: '80' });
        const prev = api.el('button', { type: 'button', text: 'prev', title: 'Previous match', 'aria-label': 'Previous match' });
        const next = api.el('button', { type: 'button', text: 'next', title: 'Next match', 'aria-label': 'Next match' });
        const bottom = api.el('button', { type: 'button', text: 'bottom', title: 'Scroll to the end and follow' });

        const fillJobs = () => {
          const jobs = api.jobs();
          sel.textContent = '';
          jobs.forEach(j => sel.appendChild(api.el('option', { value: j.id, text: jobLabel(j) })));
          if (s.id) sel.value = s.id;
        };
        const reset = id => {
          s.gen++; clearTimeout(s.timer);
          Object.assign(s, { id, off: -1, lines: [], partial: '', done: false, error: '', cur: -1, newWhilePaused: 0, dirty: true, busy: false, stick: true });
          s.timer = setTimeout(poll, 0);
          draw();
        };

        function poll() {
          if (s.closed || !s.id || s.busy) return;
          const gen = s.gen;
          s.busy = true;
          let p;
          try { p = get('/api/jobs/' + encodeURIComponent(s.id) + '/log?offset=' + s.off + (api.demo && api.demo.active ? '&ansi=1' : '')); } catch (e) { p = Promise.reject(e); }
          p.then(r => {
            if (s.closed || gen !== s.gen) return;
            s.busy = false; s.error = '';
            const text = r && typeof r.text === 'string' ? r.text : '';
            const total = r && Number.isFinite(r.offset) ? r.offset : s.off;
            if (s.off >= 0 && total < s.off) { s.lines = []; s.partial = ''; }   // the log started over
            s.off = total;
            s.done = !!(r && r.done);
            const got = splitChunk(s.partial, text, s.done);
            s.partial = got.partial;
            if (got.lines.length || text) {
              s.lines = s.lines.concat(got.lines);
              if (s.lines.length > MAX_LINES) s.lines = s.lines.slice(-MAX_LINES);
              if (s.paused) s.newWhilePaused += got.lines.length; else s.dirty = true;
            }
            draw();
            if (!s.done) s.timer = setTimeout(poll, POLL_MS);
          }).catch(e => {
            if (s.closed || gen !== s.gen) return;
            s.busy = false; s.error = String((e && e.message) || e).slice(0, 120);
            draw();
            s.timer = setTimeout(poll, POLL_MS * 3);
          });
        }

        function draw() {
          if (s.closed) return;
          if (s.dirty && !s.paused) render();
          const bits = [];
          if (!s.id) bits.push('No jobs to follow.');
          else bits.push(s.done ? 'finished: end of log' : 'following');
          bits.push(s.lines.length + ' lines');
          if (s.paused) bits.push('paused' + (s.newWhilePaused ? ', ' + s.newWhilePaused + ' new' : ''));
          if (s.query) bits.push(s.hits ? 'match ' + (s.cur + 1) + ' of ' + s.hits : 'no match');
          if (s.error) bits.push('error: ' + s.error);
          status.textContent = bits.join(' | ');
        }

        function render() {
          s.dirty = false;
          const st = newState();
          const parsed = s.lines.map(l => parseLine(l, st));
          if (s.partial) parsed.push(parseLine(s.partial, st));
          const frag = document.createDocumentFragment();
          const q = s.query;
          let hitNo = 0;
          parsed.forEach(segs => {
            const row = api.el('div', { className: 'ln' });
            const hits = q ? findHits(segs.map(x => x.t).join(''), q) : [];
            markSegments(segs, hits, q.length, hitNo).forEach(x => {
              if (!x.k && x.hit < 0) { row.appendChild(document.createTextNode(x.t)); return; }
              const sp = api.el('span', { className: (x.k + (x.hit >= 0 ? ' hit' : '')).trim() });
              sp.textContent = x.t;
              if (x.hit >= 0) sp.dataset.hit = String(x.hit);
              row.appendChild(sp);
            });
            hitNo += hits.length;
            frag.appendChild(row);
          });
          s.hits = hitNo;
          if (s.cur >= hitNo) s.cur = hitNo - 1;
          out.textContent = '';
          out.appendChild(frag);
          if (q && s.cur >= 0) markCurrent();
          else if (s.stick) out.scrollTop = out.scrollHeight;
        }
        function markCurrent() {
          const hitsEls = out.querySelectorAll('.hit');
          hitsEls.forEach(h => h.classList.toggle('cur', Number(h.dataset.hit) === s.cur));
          const el2 = out.querySelector('.hit.cur');
          if (el2) {
            const a = el2.getBoundingClientRect(), b = out.getBoundingClientRect();
            out.scrollTop += a.top - b.top - out.clientHeight / 2;
            s.stick = false;
          }
        }
        function step(dir) {
          if (!s.hits) return;
          s.cur = (s.cur + dir + s.hits) % s.hits;
          markCurrent();
          draw();
        }
        function runSearch() {
          s.query = search.value.slice(0, 80);
          s.cur = s.query ? 0 : -1;
          s.dirty = true;
          render();   // also while paused: searching reads what is on screen
          draw();
        }

        out.addEventListener('scroll', () => { s.stick = out.scrollTop + out.clientHeight >= out.scrollHeight - 8; });
        sel.addEventListener('change', () => reset(sel.value));
        pause.addEventListener('click', () => {
          s.paused = !s.paused;
          pause.setAttribute('aria-pressed', String(s.paused));
          pause.textContent = s.paused ? 'resume' : 'pause';
          if (!s.paused) { s.newWhilePaused = 0; s.dirty = true; }
          draw();
        });
        bottom.addEventListener('click', () => { s.stick = true; out.scrollTop = out.scrollHeight; });
        search.addEventListener('input', runSearch);
        search.addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); step(ev.shiftKey ? -1 : 1); } });
        prev.addEventListener('click', () => step(-1));
        next.addEventListener('click', () => step(1));

        el.appendChild(api.el('div', { className: 'bar' }, [sel, pause, bottom]));
        el.appendChild(api.el('div', { className: 'bar' }, [search, prev, next]));
        el.appendChild(out);
        el.appendChild(status);
        s.id = pickJob(null);
        fillJobs();
        if (s.id) sel.value = s.id;
        reset(s.id);
      }

      btn.addEventListener('click', open);
    },
  };
  krOffice.register(mod);
})();
