'use strict';
// kr office module "accountant": ledger: the accountant desk, a wall display of the estimated spend and the ledger panel.
//
// What it works from (all of it is already on the page, nothing new is read):
//   - jobs: result.began_at and result.ended_at when result.json has them, else started_at plus elapsed (seconds);
//   - sessions: /api/session, started, last_used and idle_timeout (age_seconds when those are missing);
//   - Kiro credits: NOT in the data. kr does not record them and the logs are not parsed for them, so the panel says so.
//
// Rates. Source: https://aws.amazon.com/bedrock/agentcore/pricing/ (Amazon Bedrock AgentCore, Runtime), read on 2026-12-08:
// the page's Runtime example prices CPU at $0.1276 per vCPU-hour and memory at $0.0169 per GB-hour, billed per second.
// The architecture guide (docs/architecture-deep-dive.md) gives the default microVM size: 2 vCPU and 8 GB. Prices change and
// differ by Region and contract: set window.krOfficeRates (before the page loads, for example from a bookmarklet or a
// local copy of the page) to override any of the keys below. Invalid values are ignored.
(function () {
  const ROOM = 'ledger', NAME = 'accountant';
  const RATES = Object.freeze({
    vcpuHour: 0.1276,   // USD per vCPU-hour
    gbHour: 0.0169,     // USD per GB-hour
    vcpu: 2,            // baseline vCPUs of one session (microVM)
    gb: 8,              // baseline memory of one session, GB
    currency: 'USD',
    source: 'AgentCore pricing page, Runtime example, 2026-12-08',
  });
  const SESSION_MAX_SECONDS = 8 * 3600;   // a session ends at 8 hours at the latest (docs/architecture-deep-dive.md)
  const HOUR = 3600, BARS = 12, LIST_MAX = 25, REFRESH_VIEW_MS = 1000;

  function pickRates(over) {   // RATES with the valid overrides applied; a new object
    const r = Object.assign({}, RATES);
    if (over && typeof over === 'object') {
      ['vcpuHour', 'gbHour'].forEach(k => { if (typeof over[k] === 'number' && isFinite(over[k]) && over[k] >= 0) r[k] = over[k]; });
      ['vcpu', 'gb'].forEach(k => { if (typeof over[k] === 'number' && isFinite(over[k]) && over[k] > 0) r[k] = over[k]; });
      if (typeof over.currency === 'string' && /^[A-Za-z]{3}$/.test(over.currency)) r.currency = over.currency.toUpperCase();
      if (typeof over.source === 'string') r.source = over.source.slice(0, 120);
      r.overridden = true;
    }
    return r;
  }
  const perSecond = r => (r.vcpu * r.vcpuHour + r.gb * r.gbHour) / HOUR;

  function money(v, cur) {   // never a bare number: the "~" says estimate; callers add the word
    const sym = cur === 'USD' ? '$' : cur + ' ';
    if (!(v > 0)) return '~' + sym + '0.00';
    return '~' + sym + (v < 1 ? v.toFixed(3) : v < 100 ? v.toFixed(2) : String(Math.round(v)));
  }
  function dur(s) {
    s = Math.max(0, Math.round(s));
    if (s < 90) return s + ' s';
    if (s < 5400) return Math.round(s / 60) + ' min';
    return (s / 3600).toFixed(1) + ' h';
  }
  const dayStart = ms => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; };

  // The job's span in epoch seconds, or null. A finished job uses result.json's own clock when it has one.
  function jobSpan(j) {
    const res = j && j.result, began = res && typeof res.began_at === 'number' ? res.began_at : null;
    const ended = res && typeof res.ended_at === 'number' ? res.ended_at : null;
    if (began !== null && ended !== null && ended >= began) return { a: began, b: began + Math.min(ended - began, SESSION_MAX_SECONDS) };
    const start = Date.parse(j && j.started_at) / 1000;
    if (!isFinite(start) || typeof j.elapsed !== 'number' || !(j.elapsed >= 0)) return null;
    return { a: start, b: start + Math.min(j.elapsed, SESSION_MAX_SECONDS) };
  }
  function mergeSpans(spans) {   // overlapping jobs share one session: count the time once
    const s = spans.slice().sort((x, y) => x.a - y.a), out = [];
    s.forEach(x => {
      const last = out[out.length - 1];
      if (last && x.a <= last.b) { if (x.b > last.b) last.b = x.b; } else out.push({ a: x.a, b: x.b });
    });
    return out;
  }
  const overlap = (spans, a, b) => spans.reduce((n, x) => n + Math.max(0, Math.min(x.b, b) - Math.max(x.a, a)), 0);

  // The whole estimate. jobs and info (the /api/session answer) are plain data; now is in seconds. Returns a new object.
  function estimate(jobs, info, nowSec, rates, opts) {
    const rate = perSecond(rates), demo = !!(opts && opts.demo);
    const rows = [], spans = [];
    let unknown = 0;
    (jobs || []).forEach(j => {
      const sp = jobSpan(j);
      if (!sp) { unknown++; return; }
      spans.push(sp);
      rows.push({ id: j.id, short: j.short, role: j.role, mode: j.mode, batch: j.batch || null, summary: j.summary || '', seconds: sp.b - sp.a, cost: (sp.b - sp.a) * rate });
    });
    const merged = mergeSpans(spans);
    const idle = info && typeof info.idle_timeout === 'number' ? info.idle_timeout : 3600;
    let sessions = [];
    if (info && Array.isArray(info.sessions)) {
      sessions = info.sessions.filter(s => s && typeof s.id === 'string').map(s => {
        let a = typeof s.started === 'number' ? s.started : (typeof s.age_seconds === 'number' ? nowSec - s.age_seconds : null);
        const last = typeof s.last_used === 'number' ? s.last_used : null;
        if (a === null && demo && s.probably_alive) a = nowSec - 7800;   // the demo fixture has no clock: an invented age, marked in the panel
        if (a === null) return { id: s.id, alive: !!s.probably_alive, known: false, seconds: 0, cost: 0, a: 0, b: 0, demo: false };
        let b = s.probably_alive ? nowSec : Math.min(last !== null ? last + idle : nowSec, nowSec);   // an ended session was billed until the idle timeout
        b = Math.max(a, Math.min(b, a + SESSION_MAX_SECONDS));
        return { id: s.id, alive: !!s.probably_alive, known: true, seconds: b - a, cost: (b - a) * rate, a, b, demo: typeof s.started !== 'number' && typeof s.age_seconds !== 'number' };
      });
    }
    const batches = new Map();
    rows.forEach(r => {
      if (!r.batch) return;
      const b = batches.get(r.batch) || { name: r.batch, jobs: 0, seconds: 0, cost: 0 };
      b.jobs++; b.seconds += r.seconds; b.cost += r.cost; batches.set(r.batch, b);
    });
    // today: the local day of now (in the demo, of the newest job, because the demo jobs are dated in the past)
    const ref = demo && merged.length ? merged[merged.length - 1].b : nowSec;
    const d0 = dayStart(ref * 1000), d1 = Math.min(d0 + 86400, Math.max(ref, d0));
    const known = sessions.filter(s => s.known);
    const todayJobs = overlap(merged, d0, d1) * rate;
    const todaySessions = known.reduce((n, s) => n + Math.max(0, Math.min(s.b, d1) - Math.max(s.a, d0)), 0) * rate;
    const basis = known.length ? 'sessions' : (merged.length ? 'jobs' : 'none');
    const bars = [];
    for (let k = BARS - 1; k >= 0; k--) { const e = Math.ceil(ref / HOUR) * HOUR - k * HOUR; bars.push(overlap(merged, e - HOUR, e) * rate); }
    return { rate, rows, batches: Array.from(batches.values()), sessions, unknown, todayJobs, todaySessions, basis,
      today: basis === 'sessions' ? todaySessions : (basis === 'jobs' ? todayJobs : 0), bars, busy: spans.length ? merged.length : 0 };
  }

  let behind = null;
  krOffice.register({
    name: NAME,
    estimate, pickRates,   // exported for the tests: pure functions
    init(api) {
      const T = api.theme, room = api.rooms.get(ROOM), reduced = api.reduced();
      const rates = pickRates(window.krOfficeRates);
      const DEMO = api.demo.active;
      const PAL = Object.freeze({ skin: '#f0c8a0', hair: '#4a2c1c', blazer: '#2f6f6a', blouse: '#f2ede2', chair: '#3a3040' });
      let on = api.prefs.get(NAME, true) !== false;
      let est = null, running = 0, rects = [], lastView = 0, visible = true;
      // text kept ready, so a frame builds no strings
      let valueText = '--', basisText = 'no data yet', barMax = 0;
      const barH = new Array(BARS).fill(0);

      api.css('.kro-acct { color: ' + T.ink + '; font-size: 12px; line-height: 1.4; }'
        + '.kro-acct h3 { margin: 12px 0 4px; font-size: 12px; color: ' + T.accent + '; }'
        + '.kro-acct p { margin: 4px 0; }'
        + '.kro-acct .kro-acct-note { color: ' + T.accent + '; border: 1px solid ' + T.panelEdge + '; padding: 4px 6px; }'
        + '.kro-acct table { border-collapse: collapse; width: 100%; }'
        + '.kro-acct th, .kro-acct td { text-align: left; padding: 2px 6px 2px 0; border-bottom: 1px solid ' + T.panelEdge + '; vertical-align: top; }'
        + '.kro-acct td.n, .kro-acct th.n { text-align: right; white-space: nowrap; }'
        + '.kro-acct .big { font-size: 18px; color: ' + T.good + '; }'
        + '.kro-acct .dim { color: ' + T.muted + '; }'
        + '.kro-acct ul { margin: 4px 0; padding-left: 18px; }'
        + '.kro-acct button.job { font: inherit; text-align: left; background: none; border: 0; color: ' + T.ink + '; text-decoration: underline; cursor: pointer; padding: 0; }'
        + '.kro-acct button.job:focus-visible { outline: 2px solid ' + T.accent + '; }');

      function nowSec() { return api.now() / 1000; }
      function recompute() {
        est = estimate(api.jobs(), api.session(), nowSec(), rates, { demo: DEMO });
        running = 0;
        api.jobs().forEach(j => { if (j.state === 'running' || j.state === 'blocked') running++; });
        valueText = est.basis === 'none' ? '--' : money(est.today, rates.currency);
        basisText = est.basis === 'sessions' ? 'estimate from sessions' : est.basis === 'jobs' ? 'estimate from job time' : 'no data yet';
        barMax = 0;
        est.bars.forEach(v => { if (v > barMax) barMax = v; });
        for (let i = 0; i < BARS; i++) barH[i] = barMax > 0 ? Math.max(est.bars[i] > 0 ? 1 : 0, Math.round(est.bars[i] / barMax * 20)) : 0;
      }
      function onTick() { if (!document.hidden && on) recompute(); }
      api.on('tick', onTick);
      document.addEventListener('visibilitychange', () => { if (!document.hidden && on) recompute(); });

      // ---------------------------------------------------------------- the panel
      function openPanel() {
        if (!est) recompute();
        const snap = estimate(api.jobs(), api.session(), nowSec(), rates, { demo: DEMO });
        const cur = rates.currency, el = api.el;
        api.panel.open({ title: 'Accountant: estimated cost (estimates only)', build(body) {
          body.classList.add('kro-acct');
          const money2 = v => money(v, cur);
          body.appendChild(el('p', { className: 'kro-acct-note', text: 'These are estimates, not your AWS bill. They are worked out in this page from run times and a list price, and they leave out several costs (see "Assumptions").' }));
          const todayRows = [
            el('p', {}, [el('span', { className: 'big', text: snap.basis === 'none' ? '--' : money2(snap.today) }), ' estimated today, ', snap.basis === 'sessions' ? 'from session time' : snap.basis === 'jobs' ? 'from job time' : 'no data yet']),
          ];
          if (snap.basis === 'sessions') todayRows.push(el('p', { className: 'dim', text: 'From the merged job time alone the estimate is ' + money2(snap.todayJobs) + '. A session is billed while it is up, also when no job runs.' }));
          body.appendChild(el('div', {}, todayRows));

          body.appendChild(el('h3', { text: 'Per session (estimated)' }));
          if (!snap.sessions.length) body.appendChild(el('p', { className: 'dim', text: 'kr has no session recorded on this machine (or this runtime is too old to say).' }));
          else body.appendChild(el('table', {}, [
            el('thead', {}, el('tr', {}, [el('th', { text: 'Session' }), el('th', { text: 'State' }), el('th', { className: 'n', text: 'Billed time' }), el('th', { className: 'n', text: 'Est. cost' })])),
            el('tbody', {}, snap.sessions.map(s => el('tr', {}, [el('td', { text: String(s.id).slice(0, 12) }), el('td', { text: s.alive ? 'probably up' : 'ended' }),
              el('td', { className: 'n', text: s.known ? dur(s.seconds) + (s.demo ? ' (demo)' : '') : 'unknown' }), el('td', { className: 'n', text: s.known ? money2(s.cost) : 'unknown' })]))),
          ]));

          body.appendChild(el('h3', { text: 'Per batch (estimated)' }));
          if (!snap.batches.length) body.appendChild(el('p', { className: 'dim', text: 'No job of the loaded list belongs to a kr fan or kr flow batch.' }));
          else body.appendChild(el('table', {}, [
            el('thead', {}, el('tr', {}, [el('th', { text: 'Batch' }), el('th', { className: 'n', text: 'Jobs' }), el('th', { className: 'n', text: 'Job time' }), el('th', { className: 'n', text: 'Est. cost' })])),
            el('tbody', {}, snap.batches.sort((x, y) => y.cost - x.cost).map(b => el('tr', {}, [el('td', { text: b.name }), el('td', { className: 'n', text: b.jobs }),
              el('td', { className: 'n', text: dur(b.seconds) }), el('td', { className: 'n', text: money2(b.cost) })]))),
          ]));

          body.appendChild(el('h3', { text: 'Per job (estimated, most expensive first)' }));
          const jobs = snap.rows.slice().sort((x, y) => y.cost - x.cost);
          if (!jobs.length) body.appendChild(el('p', { className: 'dim', text: 'No job with a known run time is loaded.' }));
          else {
            body.appendChild(el('table', {}, [
              el('thead', {}, el('tr', {}, [el('th', { text: 'Job' }), el('th', { text: 'Role' }), el('th', { className: 'n', text: 'Run time' }), el('th', { className: 'n', text: 'Est. cost' })])),
              el('tbody', {}, jobs.slice(0, LIST_MAX).map(r => el('tr', {}, [
                el('td', {}, el('button', { type: 'button', className: 'job', 'aria-label': 'Open job ' + r.short, on: { click: () => { api.panel.close(); api.openJob(r.id); } },
                  text: r.short + '  ' + String(r.summary).slice(0, 44) })),
                el('td', { text: r.role || '' }), el('td', { className: 'n', text: dur(r.seconds) }), el('td', { className: 'n', text: money2(r.cost) })]))),
            ]));
            if (jobs.length > LIST_MAX) body.appendChild(el('p', { className: 'dim', text: (jobs.length - LIST_MAX) + ' cheaper jobs are not listed.' }));
          }
          if (snap.unknown) body.appendChild(el('p', { className: 'dim', text: snap.unknown + ' loaded jobs have no usable run time and are left out.' }));

          body.appendChild(el('h3', { text: 'Assumptions' }));
          body.appendChild(el('ul', {}, [
            el('li', { text: 'Rate used: ' + money2(snap.rate * HOUR) + ' per hour of one session (estimate) = ' + rates.vcpu + ' vCPU x ' + rates.vcpuHour + ' + ' + rates.gb + ' GB x ' + rates.gbHour + ' per hour, billed per second, ' + cur + '.' + (rates.overridden ? ' Overridden by window.krOfficeRates.' : '') }),
            el('li', { text: 'Source: ' + rates.source + '. Prices change and differ by Region and contract.' }),
            el('li', { text: 'Every session is priced at its baseline size (' + rates.vcpu + ' vCPU, ' + rates.gb + ' GB). Bursts above it are not counted, and CPU that sits idle is billed less in reality, so a real bill can be higher or lower.' }),
            el('li', { text: 'A job is priced as if it had a session to itself, from its start to its end. Jobs that run together share one session, so job costs do not add up to the session cost; the per-job and per-batch figures only compare jobs.' }),
            el('li', { text: 'A session is priced from its start until now while it is probably up, and until its last use plus the idle timeout once it has ended (at most 8 hours). kr cannot ask AWS, so this is a guess; kr stop ends the bill.' }),
            el('li', { text: 'Today means since midnight on this computer.' + (DEMO ? ' In the demo it is the day of the newest demo job, and the demo session has an invented age.' : '') }),
            el('li', { text: 'Not included: Kiro credits (billed to your Kiro account; kr does not record them and the job logs are not read for them, so no number is shown), the NAT gateway, S3, ECR, CodeBuild and model usage outside Kiro.' }),
          ]));
          body.appendChild(el('p', {}, el('button', { type: 'button', text: 'hide the accountant', on: { click: () => { api.prefs.set(NAME, false); api.panel.close(); } } })));
        } });
      }

      // ---------------------------------------------------------------- regions: the desk and the display, or one switch when it is off
      let regs = [];
      const x0 = room.x, y0 = room.y, dx = x0 + 92, dy = y0 + 88;
      function syncRegions() {
        regs.forEach(r => r.remove()); regs = [];
        if (on) {
          regs.push(api.regions.add({ id: 'display', x: x0 + 8, y: y0 + 6, w: 172, h: 38, label: 'Wall display: estimated spend today. Open the ledger', onClick: openPanel }));
          regs.push(api.regions.add({ id: 'desk', x: dx - 40, y: dy - 30, w: 80, h: 44, label: 'Accountant desk: open the ledger with estimated cost', onClick: openPanel }));
        } else {
          regs.push(api.regions.add({ id: 'show', x: x0 + 8, y: y0 + 40, w: 172, h: 36, label: 'The accountant is hidden. Show it again',
            onClick: () => { api.prefs.set(NAME, true); } }));
        }
      }
      syncRegions();
      api.on('pref', e => {
        if (e.key !== NAME) return;
        on = api.prefs.get(NAME, true) !== false; syncRegions();
        if (on) recompute();
      });
      if (on) recompute();

      // ---------------------------------------------------------------- the room
      function isVisible() {   // at most once a second: is the room inside the window?
        const t = performance.now();
        if (t - lastView < REFRESH_VIEW_MS) return visible;
        lastView = t;
        const cv = document.getElementById('cv');
        if (!cv) return (visible = true);
        const b = cv.getBoundingClientRect(), k = b.width / api.world.w;
        visible = b.left + (x0 + room.w) * k > 0 && b.left + x0 * k < window.innerWidth && b.top + (y0 + room.h) * k > 0 && b.top + y0 * k < window.innerHeight;
        return visible;
      }
      function drawFloor() {
        const rect = api.rect;
        // rug under the desk
        rect(dx - 46, dy + 8, 92, 24, T.carpet); rect(dx - 44, dy + 10, 88, 20, T.wallDark); rect(dx - 42, dy + 12, 84, 16, T.carpet);
        // filing cabinet
        rect(x0 + 10, y0 + 56, 22, 42, T.metal); rect(x0 + 10, y0 + 56, 22, 2, T.muted);
        for (let i = 0; i < 3; i++) { rect(x0 + 12, y0 + 60 + i * 12, 18, 10, T.panelEdge); rect(x0 + 18, y0 + 63 + i * 12, 6, 2, T.accent); }
        rect(x0 + 10, y0 + 98, 22, 2, T.shadow);
        // plant
        rect(x0 + 158, y0 + 82, 12, 10, T.floorDark); rect(x0 + 159, y0 + 82, 10, 2, T.floor);
        rect(x0 + 160, y0 + 70, 3, 12, T.good); rect(x0 + 164, y0 + 66, 3, 16, T.good); rect(x0 + 156, y0 + 74, 4, 3, T.good); rect(x0 + 168, y0 + 72, 4, 3, T.good);
      }
      function drawDisplay(t) {
        const rect = api.rect, text = api.text, lit = !reduced && running > 0 && Math.floor(t * 2) % 2 === 0;
        rect(x0 + 6, y0 + 4, 176, 42, T.metal); rect(x0 + 8, y0 + 6, 172, 38, T.panelEdge);
        rect(x0 + 9, y0 + 7, 170, 36, '#0b1a14');   // a dark screen, as the other monitors of the office have
        text('EST. SPEND TODAY', x0 + 14, y0 + 13, T.good, 4.5, 'left');
        text(valueText, x0 + 14, y0 + 28, T.accent, 13, 'left');
        text(basisText, x0 + 14, y0 + 39, T.muted, 4.5, 'left');
        // the last 12 hours by job time
        text('last 12 h', x0 + 170, y0 + 13, T.muted, 4.5, 'right');
        for (let i = 0; i < BARS; i++) {
          const h = barH[i];
          rect(x0 + 112 + i * 5, y0 + 41, 4, 1, T.panelEdge);
          if (h > 0) rect(x0 + 112 + i * 5, y0 + 41 - h * 0.85, 4, h * 0.85, i === BARS - 1 ? T.accent : T.good);
        }
        rect(x0 + 174, y0 + 8, 3, 3, lit ? T.good : T.stale);   // the lamp blinks while a job runs
      }
      function drawAccountant(t) {
        const rect = api.rect, text = api.text, typing = !reduced && running > 0;
        const cx = dx, cy = dy - 3, tap = typing ? Math.floor(t * 4) % 2 : 0;
        // chair, torso, arms, head
        rect(cx - 8, cy - 16, 16, 18, PAL.chair); rect(cx - 7, cy - 15, 14, 14, T.wallDark);
        rect(cx - 5, cy - 14, 10, 10, PAL.blazer); rect(cx - 2, cy - 14, 4, 4, PAL.blouse); rect(cx - 5, cy - 14, 2, 3, T.wallDark);
        rect(cx - 7, cy - 12, 2, 8, PAL.blazer); rect(cx + 5, cy - 12, 2, 8, PAL.blazer);
        rect(cx - 7 + (tap ? 3 : 0), cy - 4, 2, 2, PAL.skin); rect(cx + 5 - (tap ? 0 : 3), cy - 4, 2, 2, PAL.skin);
        rect(cx - 4, cy - 22, 8, 8, PAL.skin);
        rect(cx - 5, cy - 24, 10, 4, PAL.hair); rect(cx - 5, cy - 22, 1, 6, PAL.hair); rect(cx + 4, cy - 22, 1, 6, PAL.hair); rect(cx - 2, cy - 27, 5, 3, PAL.hair);   // hair with a bun
        rect(cx - 3, cy - 19, 2, 2, T.panelEdge); rect(cx + 1, cy - 19, 2, 2, T.panelEdge);   // glasses
        rect(cx - 2, cy - 18, 1, 1, T.ink); rect(cx + 2, cy - 18, 1, 1, T.ink); rect(cx - 1, cy - 19, 2, 1, T.panelEdge);
        rect(cx - 1, cy - 15, 2, 1, T.bad);
        // desk in front of her
        const w = 80, left = dx - w / 2;
        rect(left, dy - 3, w, 15, T.floor); rect(left, dy - 3, w, 3, T.accent); rect(left, dy + 9, w, 3, T.floorDark);
        rect(left, dy + 12, w, 2, T.shadow);
        // calculator (its screen shows a few changing digits while she types)
        rect(left + 6, dy - 9, 15, 12, T.metal); rect(left + 7, dy - 8, 13, 3, T.glass);
        rect(left + 8, dy - 7, 3 + (tap ? 2 : 0), 1, T.paperInk); rect(left + 14, dy - 7, 4, 1, T.paperInk);
        for (let r = 0; r < 2; r++) for (let c = 0; c < 4; c++) rect(left + 8 + c * 3, dy - 4 + r * 3, 2, 2, c === 3 ? T.accent : T.ink);
        // ledger book, open, with ruled lines and a pen
        rect(left + w - 30, dy - 8, 24, 10, T.bad); rect(left + w - 29, dy - 7, 11, 8, T.paper); rect(left + w - 17, dy - 7, 11, 8, T.paper);
        for (let i = 0; i < 3; i++) { rect(left + w - 27, dy - 5 + i * 2, 7, 1, T.stale); rect(left + w - 15, dy - 5 + i * 2, 7, 1, T.stale); }
        rect(left + w - 18, dy - 7, 1, 8, T.bad);
        rect(left + w - 34, dy - 4, 1, 6, T.accent); rect(left + w - 34, dy + 2, 1, 1, T.ink);
        // name plate
        rect(dx - 13, dy + 1, 26, 7, T.accent); text('ACCTS', dx, dy + 4.7, T.paperInk, 5);
      }
      api.scene.add({ y: dy + 2, draw(ctx, t) { if (on && isVisible()) drawAccountant(t); } });

      behind = t => {
        if (document.hidden || !isVisible()) return;
        if (on) { drawFloor(); drawDisplay(t); }
        else api.text('accountant hidden: click to show', x0 + room.w / 2, y0 + 58, T.muted, 4.5, 'center');
      };
    },
    drawBehind(ctx, t) { if (behind) behind(t); },
  });
})();
