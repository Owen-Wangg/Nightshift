// ns-order: 280
'use strict';
// ns office module "phone": below about 700 px of width the tiny canvas is replaced by a list of the jobs (state, role, short id,
// summary, run time). A tap or Enter opens the job panel. The filters are collapsed behind one "filters" button, and an
// "office" button shows the canvas anyway ("list" brings the list back). The list is read-only: it never runs a command.
// `#phone=1` forces the phone layout on a wide window (for pictures and tests), the pref "phone" set to false switches it off.
// It uses api.on('tick') for the jobs (so no copy is made per frame), api.openJob, api.el (textContent only) and api.css.
(function () {
  const NAME = 'phone', MAX_WIDTH = 699, MAX_ROWS = 200;

  function stateOf(j) {   // the same five states as the filter of the page
    if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'failed';
    if (j.state === 'stale') return 'stale';
    return j.activity === 'blocked' ? 'blocked' : 'running';
  }
  function fmtDur(s) {
    if (s === null || s === undefined || typeof s !== 'number' || !isFinite(s)) return '-';
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return h ? h + 'h ' + m + 'm' : (m ? m + 'm ' + x + 's' : x + 's');
  }
  // rows: newest first (the ISO start time sorts as text), capped; plain strings only
  function rows(jobs) {
    return (Array.isArray(jobs) ? jobs : []).filter(j => j && typeof j.id === 'string').slice()
      .sort((a, b) => String(b.started_at || '').localeCompare(String(a.started_at || '')))
      .slice(0, MAX_ROWS)
      .map(j => ({ id: j.id, state: stateOf(j), role: String(j.role || 'dev'), short: String(j.short || j.id.slice(-4)),
        summary: String(j.summary || '').slice(0, 160), time: fmtDur(j.elapsed) }));
  }

  let off = false;
  const mod = {
    name: NAME, rows, stateOf, fmtDur,
    init(api) {
      if (api.prefs.get('phone', true) === false) return;
      const root = document.documentElement, main = document.querySelector('main'), bar = document.getElementById('filters');
      if (!main || !bar) return;
      api.css([
        '#phoneBar { display: none; gap: 6px; flex-basis: 100%; }',
        'html.ns-phone #phoneBar { display: flex; }',
        '#phoneBar button { flex: 1; min-height: 36px; font-size: 14px; }',
        '#phoneBar button[aria-pressed="true"] { background: #55426a; border-color: #ffd58a; }',
        'html.ns-phone:not(.ns-phone-filters) #filters > :not(#phoneBar) { display: none !important; }',
        '#phoneList { display: none; flex: 1; min-width: 0; min-height: 0; overflow: auto; background: #14101a; padding: 6px; }',
        'main.ns-phone-list #phoneList { display: block; }',
        'main.ns-phone-list #stage { display: none !important; }',
        '.ph-row { display: block; width: 100%; text-align: left; margin: 0 0 6px; padding: 8px 10px; min-height: 52px; color: #f2ead8;',
        '  background: #231c29; border: 1px solid #3d3247; border-left-width: 6px; border-radius: 3px; font: inherit; }',
        '.ph-row:focus-visible { outline: 2px solid #ffd58a; }',
        '.ph-row.s-running { border-left-color: #3d8bd9; } .ph-row.s-blocked { border-left-color: #e8a43a; }',
        '.ph-row.s-done { border-left-color: #1fbf4a; } .ph-row.s-failed { border-left-color: #d94141; } .ph-row.s-stale { border-left-color: #8a909a; }',
        '.ph-top { display: flex; gap: 8px; align-items: baseline; font-size: 13px; color: #b9acc7; }',
        '.ph-state { font-weight: bold; color: #f2ead8; } .ph-time { margin-left: auto; white-space: nowrap; }',
        '.ph-sum { display: block; margin-top: 3px; font-size: 14px; overflow-wrap: anywhere; }',
        '.ph-empty { color: #b9acc7; padding: 12px; }',
      ].join('\n'));

      const list = api.el('div', { id: 'phoneList', role: 'region', 'aria-label': 'Jobs, as a list' });
      main.insertBefore(list, main.firstChild);
      const bFilters = api.el('button', { type: 'button', text: 'filters', 'aria-pressed': 'false', 'aria-controls': 'filters',
        title: 'Show or hide the filters' });
      const bOffice = api.el('button', { type: 'button', text: 'office', 'aria-pressed': 'false',
        title: 'Show the office canvas instead of the list' });
      const phoneBar = api.el('div', { id: 'phoneBar' }, [bFilters, bOffice]);
      bar.insertBefore(phoneBar, bar.firstChild);

      const mq = window.matchMedia ? window.matchMedia('(max-width: ' + MAX_WIDTH + 'px)') : null;
      let narrow = false, showOffice = false, filtersOpen = false, sig = '', last = [];
      const timeline = document.getElementById('timeline');
      const render = () => {
        const on = narrow && !off;
        root.classList.toggle('ns-phone', on);
        const listOn = on && !showOffice && !(timeline && !timeline.hidden);
        main.classList.toggle('ns-phone-list', listOn);
        root.classList.toggle('ns-phone-filters', filtersOpen);
        bFilters.setAttribute('aria-pressed', filtersOpen ? 'true' : 'false');
        bOffice.setAttribute('aria-pressed', showOffice ? 'true' : 'false');
        bOffice.textContent = showOffice ? 'list' : 'office';
        bOffice.title = showOffice ? 'Show the list of jobs' : 'Show the office canvas instead of the list';
        list.hidden = !listOn;
        if (!listOn) return;
        const s = JSON.stringify(last);
        if (s === sig) return;
        sig = s;
        const focused = document.activeElement && document.activeElement.getAttribute ? document.activeElement.getAttribute('data-id') : null;
        while (list.firstChild) list.removeChild(list.firstChild);
        if (!last.length) list.appendChild(api.el('p', { className: 'ph-empty', text: 'No jobs yet.' }));
        last.forEach(r => {
          list.appendChild(api.el('button', { type: 'button', className: 'ph-row s-' + r.state, 'data-id': r.id,
            'aria-label': r.state + ', ' + r.role + ' ' + r.short + ': ' + r.summary + ', ' + r.time + '. Open the job.',
            on: { click: () => api.openJob(r.id) } }, [
            api.el('span', { className: 'ph-top' }, [
              api.el('span', { className: 'ph-state', text: r.state }), api.el('span', { text: r.role + ' ' + r.short }),
              api.el('span', { className: 'ph-time', text: r.time })]),
            api.el('span', { className: 'ph-sum', text: r.summary || '(no summary)' })]));
        });
        if (focused) { const again = Array.from(list.children).find(c => c.getAttribute('data-id') === focused); if (again) again.focus(); }
      };
      const measure = () => { narrow = api.flag('phone') === '1' || (mq ? mq.matches : false); render(); };
      bFilters.addEventListener('click', () => { filtersOpen = !filtersOpen; render(); });
      bOffice.addEventListener('click', () => { showOffice = !showOffice; render(); });
      if (mq) { if (mq.addEventListener) mq.addEventListener('change', measure); else if (mq.addListener) mq.addListener(measure); }
      window.addEventListener('hashchange', measure);
      if (timeline && window.MutationObserver) new MutationObserver(render).observe(timeline, { attributes: true, attributeFilter: ['hidden'] });
      api.on('tick', e => { last = rows(e.jobs); render(); });
      api.on('pref', e => { if (e.key === 'phone') { off = e.value === false; render(); } });
      last = rows(api.jobs());
      measure();
    },
  };
  nsOffice.register(mod);
})();
