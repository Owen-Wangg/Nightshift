// kr-order: 260
'use strict';
// kr office module "compare": put two jobs side by side (duration, state and exit reason, diff size, tests,
// branch, summary). Typically two jobs of one kr fan batch. Open it from the compare button in the filter bar
// or from the job panel (it then starts from the open job). The batch filter (the chips) picks the batch.
// Read-only: the only action is copying text. All job text is untrusted and goes in with textContent (api.el).
(function () {
  const NAME = 'compare';

  /* ---------------------------------------------------------------- pure helpers (also used by the tests) */
  function fmtDur(s) {
    if (s === null || s === undefined || typeof s !== 'number' || !isFinite(s)) return '-';
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return h ? h + 'h ' + m + 'm' : (m ? m + 'm ' + x + 's' : x + 's');
  }
  function stateOf(j) {
    if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'failed';
    if (j.state === 'stale') return 'stale';
    return j.activity === 'blocked' ? 'blocked' : 'running';
  }
  const EXIT = { 0: 'ok', 1: 'the agent or command failed', 2: 'bad usage', 124: 'timed out', 126: 'could not run', 127: 'command not found' };
  function exitText(j) {
    if (j.state !== 'finished') return '-';
    const c = j.exit_code;
    if (c === null || c === undefined) return '-';
    let t = 'exit ' + c;
    const why = EXIT[c] || (c > 128 && c < 160 ? 'signal ' + (c - 128) : '');
    if (why) t += ' (' + why + ')';
    const r = j.result && j.result.reason;
    if (c !== 0 && r) t += ': ' + String(r);
    else if (c !== 0 && j.error_line) t += ': ' + String(j.error_line);
    return t.slice(0, 200);
  }
  function diffText(j) {
    const d = j.result && j.result.diff;
    if (!d || typeof d.files !== 'number') return '-';
    return d.files + (d.files === 1 ? ' file' : ' files') + ', +' + d.added + ' -' + d.deleted + ', ' + d.commits + (d.commits === 1 ? ' commit' : ' commits');
  }
  function testsText(j) {
    const t = j.tests;
    if (!t || typeof t.passed !== 'number') return '-';
    return t.passed + ' passed' + (t.failed ? ', ' + t.failed + ' failed' : '');
  }
  // [label, a-value, b-value, differs] for two jobs
  function rows(a, b) {
    const f = [
      ['state', j => stateOf(j)],
      ['exit reason', exitText],
      ['duration', j => (j.elapsed_approx ? '~' : '') + fmtDur(j.elapsed)],
      ['diff size', diffText],
      ['tests', testsText],
      ['branch', j => (j.branch ? String(j.branch) : '-')],
      ['role', j => String(j.role || '-')],
      ['repo', j => String(j.repo || '-')],
      ['batch', j => (j.batch ? String(j.batch) : '-')],
      ['summary', j => String(j.summary || '-').slice(0, 120)],
    ];
    return f.map(([k, fn]) => { const x = fn(a), y = fn(b); return [k, x, y, x !== y]; });
  }
  function markdown(a, b) {
    const name = j => (/^[0-9a-f]{4}$/.test(j.short) ? j.short : j.id);
    const esc = s => String(s).replace(/\|/g, '\\|').replace(/[\r\n]+/g, ' ');
    const out = ['| | ' + esc(name(a)) + ' | ' + esc(name(b)) + ' |', '| --- | --- | --- |'];
    rows(a, b).forEach(r => out.push('| ' + r[0] + ' | ' + esc(r[1]) + ' | ' + esc(r[2]) + ' |'));
    return out.join('\n');
  }
  // The default pair: the two newest jobs of the batch (when one is chosen), else the open job and the
  // newest other job of its batch (or any), else the two newest finished jobs (or the two newest jobs).
  function pickPair(jobs, batch, openId) {
    const byNew = jobs.slice().sort((x, y) => (x.id < y.id ? 1 : -1));
    const pool = batch ? byNew.filter(j => j.batch === batch) : byNew;
    const open = openId && byNew.find(j => j.id === openId);
    if (open) {
      const mates = open.batch ? byNew.filter(j => j.batch === open.batch && j.id !== open.id) : [];
      const other = mates[0] || byNew.find(j => j.id !== open.id);
      return [open.id, other ? other.id : ''];
    }
    const fin = pool.filter(j => j.state === 'finished'), pair = fin.length >= 2 ? fin : pool;   // finished jobs have an outcome to compare
    return [pair[0] ? pair[0].id : '', pair[1] ? pair[1].id : ''];
  }

  krOffice.register({
    name: NAME,
    testing: { fmtDur, stateOf, exitText, diffText, testsText, rows, markdown, pickPair },
    init(api) {
      const th = api.theme;
      if (api.demo && api.demo.active && api.flag('compare') === 'demo') api.demo.want('jobs');
      api.css(
        '.kro-cmp p.hint { margin: 0 0 8px; font-size: 12px; color: ' + th.muted + '; }' +
        '.kro-cmp .pick { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin: 0 0 8px; }' +
        '.kro-cmp .pick label { display: flex; gap: 4px; align-items: center; font-size: 12px; }' +
        '.kro-cmp .pick select { max-width: 260px; }' +
        '.kro-cmp table { border-collapse: collapse; width: 100%; table-layout: fixed; font-size: 12px; }' +
        '.kro-cmp th, .kro-cmp td { text-align: left; vertical-align: top; padding: 4px 6px; border-bottom: 1px solid ' + th.muted + '55; overflow-wrap: anywhere; }' +
        '.kro-cmp th.k { width: 22%; color: ' + th.muted + '; font-weight: normal; }' +
        '.kro-cmp td.diff { background: ' + th.warn + '2e; }' +
        '.kro-cmp td.s-done { color: ' + th.good + '; } .kro-cmp td.s-failed { color: ' + th.bad + '; }' +
        '.kro-cmp td.s-blocked { color: ' + th.blocked + '; } .kro-cmp td.s-stale { color: ' + th.stale + '; }' +
        '.kro-cmp .row { display: flex; gap: 8px; margin: 8px 0 0; align-items: center; }' +
        '.kro-cmp .st { font-size: 12px; color: ' + th.good + '; }');

      const live = api.el('div', { className: 'sr', role: 'status', 'aria-live': 'polite' });
      document.body.appendChild(live);
      const say = msg => { live.textContent = msg; };

      const label = j => (/^[0-9a-f]{4}$/.test(j.short) ? j.short : j.id) + ' ' + String(j.role || '') + ': ' + String(j.summary || '').slice(0, 50);
      const openPanelJob = () => {   // the job open in the side panel, if any
        const p = document.getElementById('panel'), t = document.getElementById('pTitle');
        if (!p || !t || !p.classList.contains('open')) return '';
        const short = (t.textContent || '').trim().split(/\s+/).pop();
        const j = api.jobs().find(x => x.short === short || x.id === short);
        return j ? j.id : '';
      };

      let panel = null, cur = { batch: '', a: '', b: '' };
      function show(startA, startB) {
        const jobs = api.jobs();
        const fb = document.getElementById('fBatch');
        const batch = fb && fb.value && fb.value !== '(no batch)' ? fb.value : '';
        const [a, b] = startA ? [startA, startB || pickPair(jobs, batch, startA)[1]] : pickPair(jobs, batch, '');
        cur = { batch, a, b };
        if (panel) panel.close();
        panel = api.panel.open({ title: 'Compare two jobs', onClose() { panel = null; }, build(el) { render(el); } });
      }
      function render(el) {
        const jobs = api.jobs().sort((x, y) => (x.id < y.id ? 1 : -1));
        const batches = Array.from(new Set(jobs.filter(j => j.batch).map(j => String(j.batch)))).sort();
        el.textContent = '';
        const root = api.el('div', { className: 'kro-cmp' });
        el.appendChild(root);
        if (jobs.length < 2) { root.appendChild(api.el('p', { className: 'hint', text: 'Two jobs are needed. There are ' + jobs.length + ' loaded.' })); return; }
        root.appendChild(api.el('p', { className: 'hint', text: 'Pick two jobs, typically from one kr fan batch. This only reads the loaded jobs; the copy button copies a Markdown table.' }));
        const pool = cur.batch ? jobs.filter(j => j.batch === cur.batch) : jobs;
        const ids = new Set(pool.map(j => j.id));
        if (!ids.has(cur.a)) cur.a = pool[0] ? pool[0].id : '';
        if (!ids.has(cur.b) || cur.b === cur.a) cur.b = (pool.find(j => j.id !== cur.a) || {}).id || '';
        const again = () => { const f = document.activeElement && document.activeElement.id; render(el); const n = f && document.getElementById(f); if (n) n.focus(); };
        const sel = (text, id, key, list) => {
          const s = api.el('select', { id, 'aria-label': text }, list.map(j => api.el('option', { value: j.id, text: label(j) })));
          s.value = cur[key];
          s.addEventListener('change', () => { cur[key] = s.value; again(); });
          return api.el('label', {}, [text, s]);
        };
        const bs = api.el('select', { id: 'kro-cmp-batch', 'aria-label': 'Batch' }, [api.el('option', { value: '', text: 'all jobs' })].concat(batches.map(n => api.el('option', { value: n, text: n }))));
        bs.value = cur.batch;
        bs.addEventListener('change', () => { cur.batch = bs.value; again(); });
        const swap = api.el('button', { type: 'button', text: 'swap', title: 'Swap the two columns' });
        swap.addEventListener('click', () => { const t = cur.a; cur.a = cur.b; cur.b = t; again(); });
        root.appendChild(api.el('div', { className: 'pick' }, [api.el('label', {}, ['batch', bs]), sel('A', 'kro-cmp-a', 'a', pool), sel('B', 'kro-cmp-b', 'b', pool), swap]));
        const A = jobs.find(j => j.id === cur.a), B = jobs.find(j => j.id === cur.b);
        if (!A || !B) { root.appendChild(api.el('p', { className: 'hint', text: 'This batch has fewer than two loaded jobs. Choose "all jobs" or another batch.' })); return; }
        const head = j => (/^[0-9a-f]{4}$/.test(j.short) ? j.short : j.id);
        const tbody = api.el('tbody', {});
        rows(A, B).forEach(r => {
          const sc = r[0] === 'state' ? [' s-' + r[1], ' s-' + r[2]] : ['', ''];
          tbody.appendChild(api.el('tr', {}, [api.el('th', { className: 'k', text: r[0] }),
            api.el('td', { className: (r[3] ? 'diff' : '') + sc[0], text: r[1] }),
            api.el('td', { className: (r[3] ? 'diff' : '') + sc[1], text: r[2] })]));
        });
        root.appendChild(api.el('table', { 'aria-label': 'Side by side comparison' }, [
          api.el('thead', {}, [api.el('tr', {}, [api.el('th', { className: 'k', text: '' }), api.el('th', { text: 'A ' + head(A) }), api.el('th', { text: 'B ' + head(B) })])]), tbody]));
        const st = api.el('span', { className: 'st', role: 'status', 'aria-live': 'polite' });
        const copy = api.el('button', { type: 'button', text: 'copy as Markdown' });
        copy.addEventListener('click', () => {
          const text = markdown(A, B);
          const ok = () => { st.textContent = 'Copied the comparison.'; say('Copied the comparison.'); };
          const no = () => { st.textContent = 'Could not copy here.'; };
          try { navigator.clipboard.writeText(text).then(ok, no); } catch (e) { no(); }
        });
        root.appendChild(api.el('div', { className: 'row' }, [copy, st]));
      }

      /* ------------------------------------------------ the buttons: filter bar and job panel */
      const btn = api.el('button', { id: 'bCompare', type: 'button', text: 'compare', title: 'Compare two jobs side by side (the batch filter picks the batch)' });
      const anchor = document.getElementById('bView'), bar = document.getElementById('filters');
      if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(btn, anchor.nextSibling); else if (bar) bar.appendChild(btn);
      btn.addEventListener('click', () => { try { show(openPanelJob(), ''); } catch (e) { say('compare failed: ' + (e && e.message)); } });
      const pb = document.getElementById('pBtns');
      if (pb) {
        const b2 = api.el('button', { id: 'bCompareJob', type: 'button', text: 'compare with...', title: 'Compare this job with another one, side by side' });
        b2.addEventListener('click', () => { try { const id = openPanelJob(); show(id, ''); } catch (e) { say('compare failed: ' + (e && e.message)); } });
        pb.appendChild(b2);
      }
    },
  });
})();
