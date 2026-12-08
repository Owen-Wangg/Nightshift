// kr-order: 190
'use strict';
// kr office module "celebrate": confetti and a short cheer when a kr flow is integrated or a kr fan batch is all done, and a
// flashing alarm light in the war room when a flow or fan job fails. Under reduced motion the confetti is a static banner and the
// light stays lit without flashing. It is read-only: nothing is run, the light's region only opens the failed job.
//
// What it uses of the api: job:finished, job:failed and batch:done (so the same events as m-warroom's tables follow), the war room
// rectangle from api.rooms (the light sits in its top right corner, clear of the plaques and tables), api.prefs for 'celebrate'
// (the whole module, default on) and the ambience prefs 'ambience-sound' / 'ambience-mute' / 'ambience-volume' (the cheer plays only
// when sound is on there; this module never turns sound on). The confetti uses the colours and the falling pattern of share's party
// mode, positions come from the time so nothing is stored. Job text is untrusted: it only reaches the page through textContent
// (the live region) and the region label, never HTML.
// Demo: ?demo=1#celebrate=demo (or #celebrate=fixture, without the timer) adds a flow, a fan batch and a failing fan job, then finishes them on a timer.
(function () {
  const NAME = 'celebrate', PREF = 'celebrate', ROOM = 'warroom';
  const W = 800, H = 390;                       // the confetti covers the office only
  const CONFETTI_MS = 4200, BANNER_MS = 6000, STATIC_BANNER_MS = 12000, ALARM_MS = 20000, PIECES = 70;
  const CLEAN = /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g;
  const clean = (s, n) => { s = String(s === null || s === undefined ? '' : s).replace(CLEAN, ''); return s.length > n ? s.slice(0, n - 1) + '\u2026' : s; };

  /* ---------------------------------------------------------------- pure helpers (also used by the tests) */
  const isFan = j => !!j && typeof j.batch === 'string' && /^fan(\s|$)/i.test(j.batch);
  const isFlow = j => !!j && typeof j.flow === 'string' && j.flow !== '';
  // 'flow' for the integrate step of a flow that exited 0, 'fan' for a finished fan batch without a failed job, null otherwise
  function winOf(name, e) {
    if (!e || e.initial) return null;
    if (name === 'job:finished') { const j = e.job; return isFlow(j) && j.step === 'integrate' && j.exit_code === 0 ? 'flow' : null; }
    if (name === 'batch:done') { const b = e.batch; return b && isFan(e.job) && b.total > 0 && b.failed === 0 ? 'fan' : null; }
    return null;
  }
  const lossOf = e => (e && !e.initial && e.job && (isFlow(e.job) || isFan(e.job)) ? true : false);
  // piece i of the confetti after `ms`: falls once from the top, sways, colour index. Nothing is stored between frames.
  function piece(i, ms) {
    const fall = Math.min(1, ms / CONFETTI_MS), delay = (i * 37 % 20) / 100;
    const k = Math.max(0, Math.min(1, (fall - delay) / (1 - delay)));
    return { x: Math.round((i * 97) % W + Math.sin(ms / 400 + i) * 8), y: Math.round(k * (H + 6)) - 6, c: i % 6, live: k > 0 && k < 1 };
  }
  const alarmLit = (t, reduced) => reduced || Math.floor(t * 3) % 2 === 0;
  const bannerText = kind => (kind === 'flow' ? 'FLOW INTEGRATED' : 'FAN BATCH DONE');

  let front = null;
  krOffice.register({
    name: NAME,
    drawFront(ctx, t, api) { if (front) front(ctx, t); },
    testing: { winOf, lossOf, piece, alarmLit, bannerText, isFan, isFlow, clean, CONFETTI_MS, PIECES },
    init(api) {
      const th = api.theme, room = api.rooms.get(ROOM);
      const still = api.flag('still') === '1';
      let on = api.prefs.get(PREF, true) !== false;
      let win = null;      // { kind, at, label }
      let alarm = null;    // { at, id, label }
      let region = null, ac = null, master = null;
      const cols = [th.bad, th.warn, th.accent, th.good, th.info, th.blocked];

      const live = api.el('div', { className: 'sr kr-celebrate-live', role: 'status', 'aria-live': 'polite' });
      document.body.appendChild(live);
      const say = msg => { live.textContent = msg; };

      /* ------------------------------------------------ the cheer: only when the ambience sound pref is on */
      const soundOn = () => api.prefs.get('ambience-sound', false) === true && api.prefs.get('ambience-mute', false) !== true;
      function gainValue() { const v = Number(api.prefs.get('ambience-volume', 0.5)); return (isFinite(v) ? Math.max(0, Math.min(1, v)) : 0.5) ** 2 * 0.7; }
      function context() {
        if (!ac) {
          const AC = window.AudioContext || window.webkitAudioContext;
          if (!AC) return null;
          ac = new AC(); master = ac.createGain(); master.connect(ac.destination);
        }
        return ac;
      }
      function cheer() {
        try {
          if (!soundOn()) return;
          const c = context();
          if (!c || c.state === 'suspended') { if (c && c.resume) c.resume(); if (!c || c.state !== 'running') return; }   // no gesture yet: stay silent
          master.gain.value = gainValue();
          if (master.gain.value <= 0) return;
          [523.25, 659.25, 783.99, 1046.5].forEach((f, i) => {   // a rising C major arpeggio, then a held top note
            const at = c.currentTime + i * 0.09, o = c.createOscillator(), g = c.createGain();
            o.type = 'triangle'; o.frequency.value = f;
            g.gain.setValueAtTime(0.5, at); g.gain.exponentialRampToValueAtTime(0.0001, at + (i === 3 ? 0.7 : 0.25));
            o.connect(g); g.connect(master); o.start(at); o.stop(at + 0.75);
          });
        } catch (e) { /* the sound is a nicety */ }
      }
      // a first click or key press lets the context start when the user turned sound on in the ambience panel
      const arm = () => {
        const go = () => { document.removeEventListener('click', go, true); document.removeEventListener('keydown', go, true); if (soundOn()) { const c = context(); if (c && c.resume) c.resume(); } };
        document.addEventListener('click', go, true); document.addEventListener('keydown', go, true);
      };
      arm();

      /* ------------------------------------------------ the alarm light region (only while it is lit) */
      const lamp = { x: room.x + room.w - 17, y: room.y + 3, w: 13, h: 12 };
      function setRegion() {
        if (alarm && !region) {
          region = api.regions.add({ id: 'celebrate-alarm', x: lamp.x - 1, y: lamp.y - 1, w: lamp.w + 2, h: lamp.h + 2, cursor: 'pointer', label: alarm.label,
            onClick: () => { if (alarm && alarm.id) api.openJob(alarm.id); } });
        } else if (alarm && region) region.update({ label: alarm.label });
        else if (!alarm && region) { region.remove(); region = null; }
      }

      function celebrate(kind, e) {
        if (!on) return;
        const name = kind === 'flow' ? clean(e.job.flow, 40) : clean(e.job.batch, 40);
        win = { kind, at: api.now(), label: name };
        say((kind === 'flow' ? 'Flow ' + name + ' is integrated.' : 'Fan batch ' + name + ' is all done.'));
        cheer();
      }
      function alarmFor(e) {
        if (!on) return;
        const j = e.job, what = isFlow(j) ? 'flow ' + clean(j.flow, 40) : 'fan batch ' + clean(j.batch, 40);
        alarm = { at: api.now(), id: j.id, label: 'Alarm: a job of ' + what + ' failed. Open job ' + clean(j.short, 12) };
        say('Alarm: a job of ' + what + ' failed.');
        setRegion();
      }
      api.on('job:finished', e => { const k = winOf('job:finished', e); if (k) celebrate(k, e); });
      api.on('batch:done', e => { const k = winOf('batch:done', e); if (k) celebrate(k, e); });
      api.on('job:failed', e => { if (lossOf(e)) alarmFor(e); });
      api.on('pref', e => {
        if (e.key !== PREF) return;
        on = e.value !== false;
        if (!on) { win = null; alarm = null; setRegion(); }
      });

      /* ------------------------------------------------ demo: ?demo=1#celebrate=demo finishes and fails the fixture jobs on a timer */
      // #celebrate=fixture only adds the jobs (the Chromium tests drive krDemo.celebrate themselves)
      const demoFlag = api.flag('celebrate');
      if (api.demo.active && (demoFlag === 'demo' || demoFlag === 'fixture')) {
        api.demo.want('celebrate');   // init runs before the first poll
        if (!still && demoFlag === 'demo' && window.krDemo && window.krDemo.celebrate) {
          [['fail', 3500], ['flow', 7000], ['fan', 13000]].forEach(([k, ms]) => setTimeout(() => { window.krDemo.celebrate(k); api.refresh(); }, ms));
        }
      }
      // #still=1 with the demo flag: a frozen picture for screenshots, the effects stand at a fixed moment
      if (api.demo.active && still && demoFlag === 'demo') {
        win = { kind: 'flow', at: api.now(), label: 'ship-it' };
        alarm = { at: api.now(), id: null, label: 'Alarm: a job of fan batch fan bad123 failed' };
        setRegion();
      }

      /* ------------------------------------------------ drawing */
      function drawLamp(t) {
        const lit = alarmLit(t, api.reduced() || still), x = lamp.x, y = lamp.y;
        api.rect(x, y + 9, 13, 3, th.metal);
        api.rect(x + 2, y + 4, 9, 6, lit ? th.bad : th.stale);
        api.rect(x + 4, y + 1, 5, 4, lit ? th.bad : th.stale);
        if (lit) { api.rect(x + 4, y + 2, 2, 2, th.paper); api.rect(x - 2, y + 6, 2, 1, th.bad); api.rect(x + 13, y + 6, 2, 1, th.bad); api.rect(x + 6, y - 1, 1, 2, th.bad); }
      }
      function drawBanner(kind, label) {
        // on the strip of floor under the last row of desks (y 371 to 387), between the desk columns
        const w = 110, x = Math.round(W / 2 - w / 2) - 60, y = H - 19;
        api.rect(x - 1, y - 1, w + 2, 17, th.metal); api.rect(x, y, w, 15, th.paper);
        api.text(bannerText(kind), x + w / 2, y + 4, th.bad, 6, 'center');
        api.text(label, x + w / 2, y + 11, th.paperInk, 5, 'center');
      }
      front = function (ctx, t) {
        if (!on || document.hidden) return;
        const now = api.now(), reduced = api.reduced();
        if (alarm && !still && now - alarm.at > ALARM_MS) { alarm = null; setRegion(); }
        if (win && !still && now - win.at > (reduced ? STATIC_BANNER_MS : Math.max(BANNER_MS, CONFETTI_MS))) win = null;
        if (alarm) drawLamp(t);
        if (!win) return;
        const ms = still ? 1500 : now - win.at;
        if (reduced) {   // the static banner stands in for the confetti
          drawBanner(win.kind, win.label); return; }
        if (ms < CONFETTI_MS) {
          for (let i = 0; i < PIECES; i++) {
            const p = piece(i, ms);
            if (p.live) api.rect(p.x, p.y, 2, 2, cols[p.c]);
          }
        }
        if (ms < BANNER_MS) drawBanner(win.kind, win.label);
      };
    },
  });
})();
