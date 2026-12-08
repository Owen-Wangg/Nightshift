// kr-order: 200
'use strict';
// kr office module "weather": seasons and weather in the windows of the office.
//   - the CEO window (118,46,40,24) and the break room window (910,142,24,16, only while the lounge module shows its room)
//     show sun, clouds, rain or snow. The weather of a day comes from the date alone: a small hash of the local year,
//     month and day picks it (weights per season), so a day always looks the same and nothing is downloaded. This module
//     never calls a weather service.
//   - seasonal touches: snow on the sills in winter, leaves on the sills and falling leaves in autumn, a sun with rays in
//     summer, a few blossoms in spring.
//   - it works with the day and night light of the ambience module (same prefs, same hour): by night the sky is dark with
//     stars when it is clear, and the 20 % dimming of the office is applied to the panes.
//   - motion: rain, snow and leaves move with the clock t; under reduced motion and with #still=1 they stand still.
//     #still=1 also fixes the date at Tue 8 Dec 2026 (like the wall module) and the hour at 10:08.
// Prefs (api.prefs): weather (default on), weather-sky (auto | sun | clouds | rain | snow), weather-season (auto | winter |
// spring | summer | autumn). The two override prefs are for looking at a look; "auto" follows the date.
(function () {
  const NAME = 'weather';
  const SKIES = [['auto', 'Follow the date'], ['sun', 'Sunny'], ['clouds', 'Cloudy'], ['rain', 'Rain'], ['snow', 'Snow']];
  const SEASONS = [['auto', 'Follow the date'], ['winter', 'Winter'], ['spring', 'Spring'], ['summer', 'Summer'], ['autumn', 'Autumn']];
  const SKY_LABEL = { sun: 'sunny', clouds: 'cloudy', rain: 'rainy', snow: 'snowy' };
  // weights out of 100: sun, clouds, rain, snow
  const WEIGHTS = { winter: [20, 30, 15, 35], spring: [30, 25, 45, 0], summer: [65, 20, 15, 0], autumn: [25, 30, 45, 0] };
  const ORDER = ['sun', 'clouds', 'rain', 'snow'];
  const MAX_DIM = 0.2;   // the same night dimming as the ambience module
  const FIXED_HOUR = { day: 12, evening: 18.6, night: 23 };
  const STILL_DATE = [2026, 11, 8], STILL_HOUR = 10 + 8 / 60;
  const CLOCK_MS = 20000;
  // the panes: the glass, the bars that stay on top of it and the sill (a strip below the window)
  const WINDOWS = [
    { id: 'ceo', name: 'CEO window', x: 118, y: 46, w: 40, h: 24, bars: [[137, 46, 2, 24], [118, 57, 40, 2]], sill: { x: 116, y: 70, w: 44 } },
    { id: 'lounge', name: 'break room window', x: 910, y: 142, w: 24, h: 16, bars: [[921, 142, 1, 16], [910, 149, 24, 1]], sill: { x: 908, y: 158, w: 28 }, needs: 'lounge' },
  ];

  const seasonOf = month => (month === 11 || month < 2 ? 'winter' : month < 5 ? 'spring' : month < 8 ? 'summer' : 'autumn');
  const hash = str => { let h = 2166136261; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; } h ^= h >>> 15; h = Math.imul(h, 2246822519) >>> 0; h ^= h >>> 13; return h >>> 0; };
  const skyOf = (y, m, d, season) => {   // the same date gives the same sky, on every machine
    const roll = hash('kr-weather:' + y + '-' + m + '-' + d) % 100, w = WEIGHTS[season];
    let acc = 0;
    for (let i = 0; i < ORDER.length; i++) { acc += w[i]; if (roll < acc) return ORDER[i]; }
    return 'clouds';
  };
  const darkness = h => (h < 5 || h >= 21 ? 1 : h < 7 ? (7 - h) / 2 : h < 18 ? 0 : (h - 18) / 3);
  const rnd = (i, k) => (hash(k + ':' + i) % 1000) / 1000;   // a fixed pseudo random number in [0,1) per particle

  let paint = null;
  krOffice.register({
    name: NAME,
    init(api) {
      const th = api.theme;
      const st = { on: true, sky: 'auto', season: 'auto' };
      const still = api.flag('still') === '1';
      let today = { sky: 'clouds', season: 'winter' }, level = 0, hourAt = -Infinity, lastKey = '';

      const readPrefs = () => {
        st.on = api.prefs.get(NAME, true) !== false;
        const s = api.prefs.get('weather-sky', 'auto'); st.sky = SKIES.some(x => x[0] === s) ? s : 'auto';
        const q = api.prefs.get('weather-season', 'auto'); st.season = SEASONS.some(x => x[0] === q) ? q : 'auto';
      };
      const compute = () => {   // the date, the weather of the day and the light; cheap, run every 20 s
        hourAt = api.now();
        const d = still ? new Date(STILL_DATE[0], STILL_DATE[1], STILL_DATE[2], 10, 8) : new Date(hourAt);
        let season = st.season === 'auto' ? seasonOf(d.getMonth()) : st.season;
        const dm = api.demo && api.demo.active && window.krDemo && window.krDemo.weather;   // ?demo=1: a fixed look from demo.js
        if (dm && st.season === 'auto' && dm.season) season = dm.season;
        const sky = st.sky !== 'auto' ? st.sky : dm && dm.sky ? dm.sky : skyOf(d.getFullYear(), d.getMonth() + 1, d.getDate(), season);
        today = { sky, season, date: d };
        const am = api.prefs.get('ambience-time', 'clock');
        let hour = FIXED_HOUR[am];
        if (hour === undefined) hour = still ? STILL_HOUR : d.getHours() + d.getMinutes() / 60;
        level = api.prefs.get('ambience', true) === false ? 0 : darkness(hour);
        if (api.prefs.get('ambience-theme', 'default') === 'cozy') level = Math.max(level, 0.8);
        const key = sky + '/' + season + '/' + (level > 0.5 ? 'night' : 'day');
        if (key !== lastKey) { lastKey = key; labelRegions(); }
      };
      const describe = () => {
        const night = level > 0.5;
        return today.season + ', ' + SKY_LABEL[today.sky] + (night ? ' night' : ' day');
      };
      const windowShown = w => !(w.needs === 'lounge' && (api.prefs.get('lounge', true) === false || !loungeOk()));
      const loungeOk = () => { try { return window.krOffice.modules().some(m => m.name === 'lounge' && m.state === 'ok'); } catch (e) { return false; } };

      // ------------------------------------------------------------ drawing
      const calm = () => api.reduced() || still;
      const cloud = (ctx, x, y, w, color) => { ctx.fillStyle = color; ctx.fillRect(x + 1, y, w - 2, 2); ctx.fillRect(x, y + 1, w, 2); ctx.fillRect(x + 3, y - 1, Math.max(2, w - 7), 1); };
      const drawPane = (ctx, w, t) => {
        const sky = today.sky, season = today.season, k = calm() ? 0 : t;
        ctx.save();
        ctx.beginPath(); ctx.rect(w.x, w.y, w.w, w.h); ctx.clip();
        ctx.globalAlpha = 1; ctx.fillStyle = th.glass; ctx.fillRect(w.x, w.y, w.w, w.h);
        if (sky !== 'sun') {   // a grey sky: rain and snow darker than plain clouds
          ctx.globalAlpha = sky === 'clouds' ? 0.45 : 0.75; ctx.fillStyle = th.stale; ctx.fillRect(w.x, w.y, w.w, w.h);
          ctx.globalAlpha = 1;
        }
        if (season === 'winter' || sky === 'snow') { ctx.fillStyle = th.paper; ctx.fillRect(w.x, w.y + w.h - 2, w.w, 2); }       // snow on the ground
        else if (season === 'autumn') { ctx.fillStyle = th.blocked; ctx.fillRect(w.x, w.y + w.h - 2, w.w, 2); }
        else { ctx.fillStyle = th.good; ctx.fillRect(w.x, w.y + w.h - 2, w.w, 2); }
        if (sky === 'sun') {
          const sx = w.x + w.w - 9, sy = w.y + 8;
          ctx.fillStyle = th.accent; ctx.fillRect(sx - 3, sy - 3, 6, 6); ctx.fillRect(sx - 4, sy - 2, 8, 4); ctx.fillRect(sx - 2, sy - 4, 4, 8);
          const ray = calm() ? 0 : Math.floor(k * 2) % 2;
          ctx.globalAlpha = 0.8; ctx.fillRect(sx - 1, sy - 7 - ray, 2, 2); ctx.fillRect(sx - 1, sy + 5 + ray, 2, 2); ctx.fillRect(sx - 7 - ray, sy - 1, 2, 2); ctx.fillRect(sx + 5 + ray, sy - 1, 2, 2);
          ctx.globalAlpha = 1;
          if (w.w >= 40) cloud(ctx, w.x + 4 + Math.floor((k * 1.5) % 6), w.y + 13, 9, th.paper);
        } else {
          const drift = Math.floor(k * 2) % w.w;
          cloud(ctx, w.x + ((3 + drift) % (w.w - 10)), w.y + 3, 10, sky === 'clouds' ? th.paper : th.muted);
          if (w.w >= 40) cloud(ctx, w.x + Math.floor((22 + drift * 0.6) % (w.w - 8)), w.y + 8, 8, sky === 'clouds' ? th.paper : th.muted);
        }
        const n = Math.max(4, Math.round(w.w * w.h / 40));
        if (sky === 'rain') {
          ctx.fillStyle = th.info;
          for (let i = 0; i < n; i++) {
            const x = w.x + Math.floor(rnd(i, 'rx') * w.w), y = w.y + 4 + Math.floor((rnd(i, 'ry') * w.h + k * 30) % (w.h - 7));
            ctx.fillRect(x, y, 1, 3);
          }
        } else if (sky === 'snow') {
          ctx.fillStyle = th.paper;
          for (let i = 0; i < n; i++) {
            const x = w.x + Math.floor((rnd(i, 'sx') * w.w + Math.sin(k * 1.3 + i) * 1.5 + w.w) % w.w), y = w.y + 3 + Math.floor((rnd(i, 'sy') * w.h + k * 5) % (w.h - 3));
            ctx.fillRect(x, y, 1, 1);
          }
        }
        if (season === 'autumn' && sky !== 'rain') {
          const cols = [th.warn, th.blocked, th.bad];
          for (let i = 0; i < Math.max(3, Math.round(w.w / 8)); i++) {
            const x = w.x + Math.floor((rnd(i, 'lx') * w.w + Math.sin(k * 1.1 + i * 2) * 3 + w.w) % (w.w - 2)), y = w.y + 2 + Math.floor((rnd(i, 'ly') * w.h + k * 4) % (w.h - 3));
            ctx.fillStyle = cols[i % 3]; ctx.fillRect(x, y, 2, 1);
          }
        }
        if (season === 'spring' && sky !== 'rain' && sky !== 'snow') {
          ctx.fillStyle = th.bad; ctx.fillRect(w.x + 3, w.y + w.h - 4, 1, 1); ctx.fillRect(w.x + w.w - 6, w.y + w.h - 5, 1, 1); ctx.fillStyle = th.accent; ctx.fillRect(w.x + 8, w.y + w.h - 4, 1, 1);
        }
        if (level > 0.05) {   // night: the dark sky of the ambience module, then stars while it is clear
          ctx.globalAlpha = Math.min(0.9, level * 0.9); ctx.fillStyle = th.panel; ctx.fillRect(w.x, w.y, w.w, w.h);
          if (level > 0.6 && (sky === 'sun' || sky === 'clouds')) {
            ctx.globalAlpha = sky === 'sun' ? 1 : 0.5; ctx.fillStyle = th.paper;
            for (let i = 0; i < Math.max(3, Math.round(w.w / 9)); i++) ctx.fillRect(w.x + 2 + Math.floor(rnd(i, 'tx') * (w.w - 4)), w.y + 2 + Math.floor(rnd(i, 'ty') * (w.h - 8)), 1, 1);
          }
          ctx.globalAlpha = MAX_DIM * level; ctx.fillStyle = th.wallDark; ctx.fillRect(w.x, w.y, w.w, w.h);   // the dimming of the whole office reaches the glass too
        }
        ctx.restore();
        ctx.globalAlpha = 1; ctx.fillStyle = th.paper;
        w.bars.forEach(b => ctx.fillRect(b[0], b[1], b[2], b[3]));   // the window bars stay on top of the glass
        if (level > 0.02) { ctx.globalAlpha = MAX_DIM * level; ctx.fillStyle = th.wallDark; w.bars.forEach(b => ctx.fillRect(b[0], b[1], b[2], b[3])); ctx.globalAlpha = 1; }
      };
      const drawSill = (ctx, w) => {
        const s = w.sill, season = today.season;
        if (season !== 'winter' && season !== 'autumn') return;
        ctx.globalAlpha = 1;
        if (season === 'winter') {   // a snow cap with two bumps
          ctx.fillStyle = th.paper; ctx.fillRect(s.x, s.y, s.w, 2);
          ctx.fillRect(s.x + 5, s.y - 1, 9, 1); ctx.fillRect(s.x + s.w - 16, s.y - 1, 7, 1);
          ctx.fillStyle = th.stale; ctx.fillRect(s.x, s.y + 2, s.w, 1);
        } else {   // leaves that landed on the ledge
          ctx.fillStyle = th.wallDark; ctx.fillRect(s.x, s.y, s.w, 1);
          const cols = [th.warn, th.blocked, th.bad];
          for (let i = 0; i < 5; i++) { ctx.fillStyle = cols[i % 3]; ctx.fillRect(s.x + 3 + Math.floor(rnd(i, 'ox') * (s.w - 8)), s.y - 1 + (i % 2), 2, 1); }
        }
        if (level > 0.02) { ctx.globalAlpha = MAX_DIM * level; ctx.fillStyle = th.wallDark; ctx.fillRect(s.x, s.y - 1, s.w, 4); ctx.globalAlpha = 1; }
      };

      // ------------------------------------------------------------ the panel and the regions
      const regionFor = {};
      function labelRegions() {
        WINDOWS.forEach(w => { const r = regionFor[w.id]; if (r) r.update({ label: 'Weather in the ' + w.name + ': ' + describe() }); });
      }
      const openPanel = () => {
        const el = api.el;
        api.panel.open({ title: 'Weather outside', build(body) {
          const d = today.date;
          body.appendChild(el('p', { text: 'Today (' + d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0') + '): ' + today.season + ', ' + SKY_LABEL[today.sky] + (level > 0.5 ? ', night' : '') + '.' }));
          body.appendChild(el('p', { text: 'The sky is picked from the date on this computer with a fixed pseudo random number, so a given day always looks the same. No weather service is called and nothing about the weather leaves the page.' }));
          const sel = (label, list, value, key) => {
            const s = el('select', { 'aria-label': label, on: { change: ev => { api.prefs.set(key, ev.target.value); } } }, list.map(x => el('option', { value: x[0], text: x[1] })));
            s.value = value;
            return el('label', { style: { display: 'flex', gap: '8px', alignItems: 'center', margin: '4px 0' } }, [el('span', { text: label }), s]);
          };
          const box = el('input', { type: 'checkbox', on: { change: ev => { api.prefs.set(NAME, ev.target.checked); } } });
          box.checked = st.on;
          body.appendChild(el('label', { style: { display: 'flex', gap: '8px', alignItems: 'center', margin: '4px 0' } }, [box, el('span', { text: 'Show the weather in the windows' })]));
          body.appendChild(sel('Sky', SKIES, st.sky, 'weather-sky'));
          body.appendChild(sel('Season', SEASONS, st.season, 'weather-season'));
        } });
      };
      const placeRegions = () => {
        WINDOWS.forEach(w => {
          const want = st.on && windowShown(w), r = regionFor[w.id];
          if (want && !r) regionFor[w.id] = api.regions.add({ id: 'window-' + w.id, x: w.x - 2, y: w.y - 2, w: w.w + 4, h: w.h + 4, cursor: 'pointer', label: 'Weather in the ' + w.name + ': ' + describe(), onClick: openPanel });
          else if (!want && r) { r.remove(); regionFor[w.id] = null; }
        });
      };

      readPrefs(); compute(); placeRegions();
      api.on('pref', () => { readPrefs(); compute(); placeRegions(); });
      api.on('tick', () => { readPrefs(); compute(); placeRegions(); });   // a pref removed with prefs.remove() sends no event; the lounge may be hidden meanwhile
      paint = (ctx, t) => {
        if (!st.on) return;
        if (api.now() - hourAt > CLOCK_MS) compute();
        WINDOWS.forEach(w => { if (windowShown(w)) { drawPane(ctx, w, t); drawSill(ctx, w); } });
        ctx.globalAlpha = 1;
      };
    },
    // drawFront runs after ambience (it is listed first), so the panes cover its single CEO sky and draw the dimming themselves
    drawFront(ctx, t) { if (paint) paint(ctx, t); },
  });
})();
