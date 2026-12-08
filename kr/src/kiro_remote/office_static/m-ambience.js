// kr-order: 60
'use strict';
// kr office module "ambience": light, themes and sound of the office, and the Office extras panel.
//   - day and night light from the local clock: window light by day, a dim office at night, a lamp only on a desk
//     whose job is running (the lamps and the dimming are plain rectangles, nothing is blurred)
//   - four looks: default, retro terminal, cozy night, high contrast (a page colour set plus a CSS filter on the world)
//   - optional sound built with WebAudio: soft keyboard clicks when a job starts, a bell when one succeeds, a buzzer
//     when one fails. Off by default; the audio context is created only after a click or a key press of the visitor.
//   - a button "Office extras" in the page header with these settings and one switch for every registered module.
// Prefs (api.prefs): ambience (lighting, default on), ambience-theme, ambience-time, ambience-sound (default off),
// ambience-volume, ambience-mute; module-NAME is read by office.js and set from the panel (applies after a reload).
(function () {
  const NAME = 'ambience';
  const THEMES = [['default', 'Default'], ['retro', 'Retro terminal'], ['cozy', 'Cozy night'], ['contrast', 'High contrast']];
  const TIMES = [['clock', 'Follow the clock'], ['day', 'Always day'], ['evening', 'Always evening'], ['night', 'Always night']];
  const FIXED_HOUR = { day: 12, evening: 18.6, night: 23 };
  const MAX_DIM = 0.2;          // alpha of the night dimming (it was 0.5 and washed the whole office out)
  const CLOCK_MS = 20000;       // the time of day is read this often
  const CSS = [
    '#kroExtras { font: inherit; color: #ffd58a; background: #3d3247; border: 1px solid #5a4a68; padding: 2px 10px; cursor: pointer; }',
    '#kroExtras:hover { background: #4d4059; }',
    '#kroExtras:focus-visible, .kra-body button:focus-visible, .kra-body input:focus-visible, .kra-body select:focus-visible { outline: 2px solid #ffd58a; outline-offset: 1px; }',
    '.kra-body { display: flex; flex-direction: column; gap: 10px; }',
    '.kra-body h3 { margin: 0 0 4px; font-size: 13px; color: #ffd58a; border-bottom: 1px solid #3d3247; }',
    '.kra-row { display: flex; align-items: center; gap: 8px; padding: 2px 0; flex-wrap: wrap; }',
    '.kra-row select, .kra-row input[type=range] { font: inherit; }',
    '.kra-note { color: #b9acc7; font-size: 12px; }',
    '.kra-btn { font: inherit; color: #e8e0d0; background: #3d3247; border: 1px solid #5a4a68; padding: 1px 8px; cursor: pointer; }',
    '.kra-btn:disabled { opacity: 0.5; cursor: default; }',
    // retro terminal: green on black
    'html.kra-retro body, html.kra-retro header, html.kra-retro #stage, html.kra-retro #filters, html.kra-retro #panel { background: #03110a; color: #6dff9a; }',
    'html.kra-retro header { border-bottom-color: #1f8f45; } html.kra-retro header h1, html.kra-retro #age, html.kra-retro #kroExtras { color: #6dff9a; }',
    'html.kra-retro #kroExtras { background: #03110a; border-color: #1f8f45; }',
    'html.kra-retro #world { filter: grayscale(1) sepia(1) hue-rotate(70deg) saturate(2.2) brightness(0.95) contrast(1.15); }',
    // cozy night: warm and dim
    'html.kra-cozy body, html.kra-cozy header, html.kra-cozy #stage, html.kra-cozy #filters, html.kra-cozy #panel { background: #241812; color: #f0dcc0; }',
    'html.kra-cozy header { border-bottom-color: #6b4a30; } html.kra-cozy #kroExtras { background: #3a2619; border-color: #7a5436; }',
    'html.kra-cozy #world { filter: sepia(0.35) saturate(1.15) brightness(0.9); }',
    // high contrast: black, white and yellow, a stronger picture
    'html.kra-contrast body, html.kra-contrast header, html.kra-contrast #stage, html.kra-contrast #filters, html.kra-contrast #panel { background: #000; color: #fff; }',
    'html.kra-contrast header { border-bottom: 3px solid #ffeb3b; } html.kra-contrast header h1, html.kra-contrast #age, html.kra-contrast #kroExtras { color: #ffeb3b; }',
    'html.kra-contrast #kroExtras { background: #000; border: 2px solid #ffeb3b; }',
    'html.kra-contrast #world { filter: contrast(1.4) saturate(1.3); }',
  ].join('\n');

  const darkness = h => {       // 0 by day (7 to 18), 1 at night, a ramp at dawn (5 to 7) and at dusk (18 to 21)
    if (h < 5 || h >= 21) return 1;
    if (h < 7) return (7 - h) / 2;
    if (h < 18) return 0;
    return (h - 18) / 3;
  };

  krOffice.register({
    name: NAME,
    init(api) {
      const th = api.theme;
      const st = { on: true, theme: 'default', time: 'clock', sound: false, volume: 0.5, mute: false };
      let hour = 12, hourAt = 0, level = 0, lamps = [], scan = null, scanFor = null;

      const readPrefs = () => {
        st.on = api.prefs.get(NAME, true) !== false;
        const t = api.prefs.get('ambience-theme', 'default'); st.theme = THEMES.some(x => x[0] === t) ? t : 'default';
        const m = api.prefs.get('ambience-time', 'clock'); st.time = TIMES.some(x => x[0] === m) ? m : 'clock';
        st.sound = api.prefs.get('ambience-sound', false) === true;
        const v = Number(api.prefs.get('ambience-volume', 0.5)); st.volume = isFinite(v) ? Math.max(0, Math.min(1, v)) : 0.5;
        st.mute = api.prefs.get('ambience-mute', false) === true;
      };
      const applyTheme = () => {
        const cl = document.documentElement.classList;
        THEMES.forEach(x => cl.toggle('kra-' + x[0], x[0] === st.theme && x[0] !== 'default'));
        document.documentElement.setAttribute('data-kra-theme', st.theme);
      };
      const clock = () => {
        hourAt = api.now();
        if (st.time !== 'clock') hour = FIXED_HOUR[st.time];
        else { const d = new Date(hourAt); hour = d.getHours() + d.getMinutes() / 60; }
        level = darkness(hour);
        if (st.theme === 'cozy') level = Math.max(level, 0.8);   // a cozy night is always evening or later
      };
      const set = (key, value) => { api.prefs.set(key, value); readPrefs(); applyTheme(); clock(); };

      // ---------------------------------------------------------------- sound
      let ac = null, master = null, noise = null, lastKind = '', lastAt = 0;
      const gain = () => (st.mute ? 0 : st.volume * st.volume * 0.7);
      const startAudio = () => {   // only called from a click or a key press
        if (!ac) {
          const AC = window.AudioContext || window.webkitAudioContext;
          if (!AC) return false;
          ac = new AC();
          master = ac.createGain(); master.gain.value = gain(); master.connect(ac.destination);
          const n = Math.floor(ac.sampleRate * 0.03), buf = ac.createBuffer(1, n, ac.sampleRate), d = buf.getChannelData(0);
          let seed = 7;
          for (let i = 0; i < n; i++) { seed = (seed * 1103515245 + 12345) & 0x7fffffff; d[i] = (seed / 0x3fffffff - 1) * (1 - i / n); }
          noise = buf;
        }
        if (ac.state === 'suspended' && ac.resume) ac.resume();
        return true;
      };
      const tone = (type, freq, at, dur, vol, out) => {
        const o = ac.createOscillator(), g = ac.createGain();
        o.type = type; o.frequency.value = freq;
        g.gain.setValueAtTime(vol, at); g.gain.exponentialRampToValueAtTime(0.0001, at + dur);
        o.connect(g); g.connect(out || master); o.start(at); o.stop(at + dur + 0.02);
      };
      const SOUNDS = {
        keys() {   // four soft clicks: short filtered noise
          [0, 0.075, 0.16, 0.22].forEach((dt, i) => {
            const s = ac.createBufferSource(), f = ac.createBiquadFilter(), g = ac.createGain(), at = ac.currentTime + dt;
            s.buffer = noise; f.type = 'bandpass'; f.frequency.value = 1800 + i * 450; f.Q.value = 0.9; g.gain.value = 0.55;
            s.connect(f); f.connect(g); g.connect(master); s.start(at);
          });
        },
        bell() { const at = ac.currentTime; tone('sine', 880, at, 1.1, 0.5); tone('sine', 1320, at, 0.8, 0.25); tone('sine', 1760, at + 0.01, 0.5, 0.12); },
        buzzer() {
          const at = ac.currentTime, f = ac.createBiquadFilter();
          f.type = 'lowpass'; f.frequency.value = 700; f.connect(master);
          tone('square', 110, at, 0.38, 0.35, f); tone('sawtooth', 116, at, 0.38, 0.3, f);
        },
      };
      const play = kind => {
        if (!st.sound || st.mute || !ac || st.volume <= 0) return;
        const now = api.now();
        if (kind === lastKind && now - lastAt < 250) return;   // a burst of events makes one sound
        lastKind = kind; lastAt = now;
        if (ac.state === 'suspended' && ac.resume) ac.resume();
        SOUNDS[kind]();
      };
      const arm = () => {   // sound was on in an earlier visit: the context waits for the first click or key press
        const go = () => { document.removeEventListener('click', go, true); document.removeEventListener('keydown', go, true); if (st.sound) startAudio(); };
        document.addEventListener('click', go, true); document.addEventListener('keydown', go, true);
      };
      api.on('job:new', e => { if (!e.initial) play('keys'); });
      api.on('job:running', () => play('keys'));
      api.on('job:resumed', e => { if (!e.initial) play('keys'); });
      api.on('job:finished', () => play('bell'));
      api.on('job:failed', () => play('buzzer'));

      // ---------------------------------------------------------------- light
      api.on('tick', e => {   // the desks whose job is running get a lamp
        const running = new Set();
        e.jobs.forEach(j => { if (j.state === 'running') running.add(j.id); });
        lamps = api.desks().filter(d => d.job && running.has(d.job));
      });
      api.on('pref', readAndApply);
      function readAndApply() { readPrefs(); applyTheme(); clock(); }

      const SKY = { x: 118, y: 46, w: 40, h: 24 };   // the window of the CEO corner
      const glow = (ctx, x, y, w, h, a) => { ctx.globalAlpha = a; ctx.fillStyle = th.accent; for (let i = 0; i < 3; i++) ctx.fillRect(x + i * 7, y + i * 5, w - i * 14, h - i * 10); };

      const scanlines = ctx => {
        const cv = ctx.canvas;
        if (scanFor !== ctx) {
          const p = document.createElement('canvas'); p.width = 1; p.height = 3;
          const pc = p.getContext('2d'); pc.fillStyle = th.panel; pc.globalAlpha = 0.3; pc.fillRect(0, 2, 1, 1);
          scan = ctx.createPattern(p, 'repeat'); scanFor = ctx;
        }
        ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.fillStyle = scan; ctx.fillRect(0, 0, cv.width, cv.height);
      };

      this.drawFront = function (ctx) {
        if (document.hidden) return;
        if (st.theme === 'retro') { ctx.save(); scanlines(ctx); ctx.restore(); }
        if (!st.on) return;
        if (api.now() - hourAt > CLOCK_MS) clock();
        const day = 1 - level;
        // the window: sky colour by the hour, stars at night
        if (level > 0.05) {
          ctx.globalAlpha = Math.min(0.9, level * 0.9); ctx.fillStyle = th.panel; ctx.fillRect(SKY.x, SKY.y, SKY.w, SKY.h);
          if (level > 0.6) { ctx.globalAlpha = 1; ctx.fillStyle = th.paper; ctx.fillRect(123, 51, 1, 1); ctx.fillRect(146, 55, 1, 1); ctx.fillRect(130, 63, 1, 1); ctx.fillRect(150, 50, 3, 3); ctx.fillStyle = th.panel; ctx.fillRect(151, 50, 2, 2); }
        }
        // window light on the carpet while there is daylight
        if (day > 0.05) {
          ctx.globalAlpha = 0.07 * day; ctx.fillStyle = level > 0.15 ? th.accent : th.paper;
          ctx.beginPath(); ctx.moveTo(120, 72); ctx.lineTo(156, 72); ctx.lineTo(166, 142); ctx.lineTo(124, 142); ctx.closePath(); ctx.fill();
          ctx.globalAlpha = 0.05 * day; ctx.fillRect(130, 142, 28, 12);
        }
        if (level > 0.02) {   // the dimming of the whole office, then the lamps
          ctx.globalAlpha = MAX_DIM * level; ctx.fillStyle = th.wallDark; ctx.fillRect(0, 0, 800, 390);
          ctx.globalAlpha = 0.04 * level; ctx.fillStyle = th.info; ctx.fillRect(0, 0, 800, 390);
          if (level > 0.3) {
            const k = Math.min(1, (level - 0.3) / 0.4);
            for (let i = 0; i < lamps.length; i++) {
              const d = lamps[i];
              glow(ctx, d.x - 46, d.y - 14, 92, 36, 0.07 * k);
              ctx.globalAlpha = k; ctx.fillStyle = th.accent; ctx.fillRect(d.x + d.w / 2 - 5, d.y - 9, 4, 3);   // the lamp head
              ctx.fillStyle = th.metal; ctx.fillRect(d.x + d.w / 2 - 4, d.y - 6, 2, 3);
            }
          }
        }
        ctx.globalAlpha = 1;
      };

      // ---------------------------------------------------------------- panel
      const el = api.el;
      const check = (text, checked, onChange, extra) => {
        const box = el('input', Object.assign({ type: 'checkbox', on: { change: ev => onChange(ev.target.checked) } }, extra || {}));
        box.checked = checked;
        return { box, row: el('label', { className: 'kra-row' }, [box, el('span', { text })]) };
      };
      const select = (label, list, value, onChange) => {
        const s = el('select', { on: { change: ev => onChange(ev.target.value) } }, list.map(x => el('option', { value: x[0], text: x[1] })));
        s.value = value;
        return el('label', { className: 'kra-row' }, [el('span', { text: label }), s]);
      };
      const build = body => {
        const reload = el('button', { type: 'button', className: 'kra-btn', text: 'Reload the page', hidden: true, on: { click: () => location.reload() } });
        const sec = (title, kids) => el('section', {}, [el('h3', { text: title })].concat(kids));
        // look
        const look = sec('Look', [
          select('Theme', THEMES, st.theme, v => set('ambience-theme', v)),
          select('Time of day', TIMES, st.time, v => set('ambience-time', v)),
        ]);
        // sound
        const tests = ['keys', 'bell', 'buzzer'].map(k => el('button', { type: 'button', className: 'kra-btn', text: 'Test ' + (k === 'keys' ? 'clicks' : k), disabled: !st.sound,
          on: { click: () => { if (startAudio()) { lastKind = ''; play(k); } } } }));
        const setTests = () => tests.forEach(b => { b.disabled = !st.sound; });
        const vol = el('input', { type: 'range', min: '0', max: '100', step: '5', 'aria-label': 'Volume', on: { input: ev => {
          set('ambience-volume', Number(ev.target.value) / 100); if (master) master.gain.value = gain(); volText.textContent = Math.round(st.volume * 100) + '%'; } } });
        vol.value = String(Math.round(st.volume * 100));
        const volText = el('span', { text: Math.round(st.volume * 100) + '%' });
        const snd = check('Sound (clicks when a job starts, a bell when it succeeds, a buzzer when it fails)', st.sound, on => {
          set('ambience-sound', on); if (on) startAudio(); setTests();
        });
        const mute = check('Mute', st.mute, on => { set('ambience-mute', on); if (master) master.gain.value = gain(); });
        const sound = sec('Sound', [snd.row, el('label', { className: 'kra-row' }, [el('span', { text: 'Volume' }), vol, volText]), mute.row,
          el('div', { className: 'kra-row' }, tests), el('div', { className: 'kra-note', text: 'Off until you switch it on. Sound starts after a click in the page.' })]);
        // modules
        const flagged = new Set((api.flag('off') || '').split(',').map(s => s.trim().toLowerCase()));
        const rows = window.krOffice.modules().map(m => {
          if (m.name === NAME) {
            const c = check('ambience: day and night light (this panel stays)', st.on, on => set(NAME, on));
            return c.row;
          }
          const byFlag = flagged.has(m.name), errored = m.state === 'error';
          const c = check(m.name + (errored ? ' (switched off after an error)' : byFlag ? ' (off by #off= in the address)' : ''),
            !errored && !byFlag && api.prefs.get('module-' + m.name, true) !== false,
            on => { api.prefs.set('module-' + m.name, on); reload.hidden = false; reload.focus(); }, { disabled: byFlag || errored });
          return c.row;
        });
        const mods = sec('Modules', rows.concat([el('div', { className: 'kra-note', text: 'A module change applies after a reload.' }), reload]));
        body.classList.add('kra-body');
        body.appendChild(look); body.appendChild(sound); body.appendChild(mods);
      };

      readAndApply();
      if (st.sound) arm();
      const btn = el('button', { id: 'kroExtras', type: 'button', text: 'Office extras', 'aria-haspopup': 'dialog',
        on: { click: () => api.panel.open({ title: 'Office extras', build }) } });
      const hdr = document.querySelector('header');
      if (hdr) hdr.appendChild(btn);
      api.css(CSS);
    },
    // no room of its own: it works on the whole office, so there is nothing to outline
  });
})();
