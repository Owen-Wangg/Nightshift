// kr-order: 180
'use strict';
// ns office module "clutter": desk clutter shows effort, plus two plants and a sleeping cat as static props.
//   - A desk whose job is running (or blocked) collects coffee cups the longer the job has run (one from 3 minutes, a
//     second from 10) and sheets of paper the more tool calls it made (one sheet per 4 calls, at most 8, in two stacks).
//   - The clutter is cleared when the job ends (finished, failed or stale), and a desk with no job is bare.
// It draws only on the free left part of the desk top, beside the keyboard and under the monitor, so it never covers a
// label, a nameplate or a character. Data: api.jobs() (elapsed, tools, state) and api.desks(); no network access.
// The cat sleeps beside the desk of the running job with the most tool calls (else in a fixed aisle); it never walks.
// Pref "clutter" (default on) switches it off. Reduced motion and #still=1 keep the steam still.
(function () {
  const NAME = 'clutter', PREF = 'clutter';
  const CUP_AT = [180, 600];       // seconds of run time for the first and the second cup
  const TOOLS_PER_SHEET = 4, MAX_SHEETS = 8;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  // Pure helper (also read by the unit tests through window.__krClutter): clutter level of a job.
  function level(job) {
    if (!job || (job.state !== 'running' && job.state !== 'blocked')) return { cups: 0, sheets: 0 };
    const el = Number(job.elapsed), tools = Number(job.tools);
    const sec = isFinite(el) && el > 0 ? el : 0, n = isFinite(tools) && tools > 0 ? tools : 0;
    return { cups: CUP_AT.filter(s => sec >= s).length, sheets: clamp(Math.floor(n / TOOLS_PER_SHEET), 0, MAX_SHEETS) };
  }

  krOffice.register({
    name: NAME,
    init(api) {
      const th = api.theme;
      let on = api.prefs.get(PREF, true) !== false;
      let byJob = new Map();
      const still = () => api.reduced() || api.flag('still');
      const refresh = () => { byJob = new Map(api.jobs().map(j => [j.id, j])); };
      refresh();
      api.on('tick', refresh);

      function drawCup(x, y, t, k) {   // 3 wide, 3 high plus a handle; x, y = top left
        const edge = th.signPlate;
        api.rect(x - 1, y - 1, 5, 5, edge);
        api.rect(x, y, 3, 3, th.paper);
        api.rect(x, y, 3, 1, th.bad);
        api.rect(x + 4, y + 1, 1, 1, edge);
        const p = still() ? 0 : Math.floor(t * 2 + k) % 2;
        api.rect(x + 1, y - 3 - p, 1, 1, th.paper);
      }
      function drawStack(x, y, n) {   // 4 wide, n sheets of 1 px on a dark base; x, y = bottom left
        api.rect(x - 1, y - n, 6, n + 2, th.signPlate);
        for (let i = 0; i < n; i++) api.rect(x + (i % 2), y - i, 4, 1, i % 2 ? th.warn : th.paper);
      }
      function drawDeskClutter(ctx, t, d) {
        const lv = level(byJob.get(d.job));
        if (!lv.cups && !lv.sheets) return;
        const x0 = d.x - d.w / 2 + 1, y = d.y;
        const a = Math.ceil(lv.sheets / 2), b = Math.floor(lv.sheets / 2);
        if (a) drawStack(x0 + 1, y + 2, Math.min(4, a));
        if (b) drawStack(x0 + 8, y + 2, Math.min(4, b));
        for (let i = 0; i < lv.cups; i++) drawCup(x0 + 1 + i * 7, y + 5, t, i + d.x);
      }
      // One scene item per desk, sorted just after the desk and the hands of the job seated there.
      const seat = new Map();   // desk key -> job id, refreshed with the poll
      // The office has a desk only while a running job sits at it, so the scene items are added the first time a spot is used.
      const known = new Set();
      const readSeats = () => {
        seat.clear();
        api.desks().forEach(d => {
          const key = d.x + ',' + d.y;
          seat.set(key, d.job);
          if (known.has(key)) return;
          known.add(key);
          api.scene.add({ y: d.y + 2.2, draw(ctx, t) {
            if (on && !document.hidden && seat.get(key)) drawDeskClutter(ctx, t, { x: d.x, y: d.y, w: d.w, job: seat.get(key) });
          } });
        });
      };
      readSeats();
      api.on('tick', readSeats);

      // ---- props: two plants and a cat that sleeps near the busiest desk (it never walks)
      const AISLE_X = [109, 211, 313, 415], AISLE_Y = [248, 293], PLANTS = [[12, 206], [790, 206]];
      const LAMP_BED = [262, 296];   // with no job at all the cat sleeps in the light of the lamp
      let bed = LAMP_BED;
      function readBed() {
        const run = new Map(api.jobs().filter(j => j.state === 'running').map(j => [j.id, Number(j.tools) || 0]));
        let best = null;
        api.desks().forEach(d => { if (d.job && run.has(d.job) && (!best || run.get(d.job) > best.n)) best = { d, n: run.get(d.job) }; });
        if (!best) { bed = LAMP_BED; return; }
        let bx = bed[0], by = bed[1], bd = 1e12;   // the nearest aisle crossing to the desk
        AISLE_X.forEach(x => AISLE_Y.forEach(y => { const dd = (x - best.d.x - 51) ** 2 + (y - best.d.y - 26) ** 2; if (dd < bd) { bd = dd; bx = x; by = y; } }));
        bed = [bx, by];
      }
      readBed(); api.on('tick', readBed);
      function drawPlant(x, y) {   // x: centre, y: the foot of the pot
        api.rect(x - 4, y - 5, 8, 5, th.floorDark); api.rect(x - 5, y - 6, 10, 2, th.carpet); api.rect(x - 3, y - 1, 6, 1, th.wallDark);
        api.rect(x, y - 12, 1, 6, th.good);
        api.rect(x - 4, y - 12, 3, 2, th.good); api.rect(x + 2, y - 13, 3, 2, th.warn); api.rect(x - 2, y - 14, 4, 2, th.good); api.rect(x - 1, y - 15, 2, 1, th.warn);
      }
      PLANTS.forEach(p => api.scene.add({ y: p[1], draw() { if (on && !document.hidden) drawPlant(p[0], p[1]); } }));
      function drawCat(t) {   // curled up, breathing by one pixel
        const cx = Math.round(bed[0]), cy = Math.round(bed[1]), body = th.blocked, dark = th.floorDark;
        api.rect(cx - 6, cy - 1, 12, 1, th.shadow);
        const br = !still() && Math.floor(t * 1.5) % 2 ? 1 : 0;
        api.rect(cx - 5, cy - 4 - br, 10, 4 + br, body); api.rect(cx - 4, cy - 5 - br, 8, 1, body);
        api.rect(cx - 2, cy - 4 - br, 1, 3, dark); api.rect(cx + 1, cy - 4 - br, 1, 3, dark);
        api.rect(cx + 3, cy - 5, 3, 3, body); api.rect(cx + 3, cy - 6, 1, 1, body); api.rect(cx + 5, cy - 6, 1, 1, body); api.rect(cx + 4, cy - 3, 2, 1, th.paper);
        api.rect(cx - 6, cy - 2, 2, 2, dark);
      }
      api.scene.add({ y: () => bed[1] + 1, draw(ctx, t) { if (on && !document.hidden) drawCat(t); } });

      if (api.debug(NAME) || api.demo.active) window.__krClutter = { level, state: () => ({ on, desks: api.desks().filter(d => d.job && (level(byJob.get(d.job)).cups || level(byJob.get(d.job)).sheets)).map(d => ({ job: d.job, ...level(byJob.get(d.job)) })) }) };
    },
  });
})();
