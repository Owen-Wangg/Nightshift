// kr-order: 120
'use strict';
// kr office module "share": save the office as a PNG (with a caption) or a 5 second GIF, plus easter eggs:
// a Konami code party mode and December lights. No dependency; the GIF encoder is below.
//
// What it uses of the api: the share button in the filter bar and api.panel for the dialog, api.on('tick') for the
// job roles (so the draw hook never copies the jobs), api.prefs for 'share' (the whole module) and 'share-eggs'
// (party mode and the lights), api.reduced() through the frame time t (0 under reduced motion: everything stands still).
// Nothing leaves the page: the files are saved by the browser from a blob.
(function () {
  const NAME = 'share';
  const W = 1200, H = 390;                    // the logical world of the canvas
  const GIF_W = 600, GIF_H = 195, GIF_FPS = 5, GIF_SECONDS = 5;
  const KONAMI = ['arrowup', 'arrowup', 'arrowdown', 'arrowdown', 'arrowleft', 'arrowright', 'arrowleft', 'arrowright', 'b', 'a'];
  const PARTY_MS = 30000, MAX_DANCERS = 20, BULB_STEP = 12;

  /* ---------------------------------------------------------------- pure helpers (also used by the tests) */
  const pad = n => String(n).padStart(2, '0');
  function stamp(d) { return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()); }
  function fileStamp(d) { return d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '-' + pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds()); }

  // The caption holds the time and the counts only: no ids, tasks, branches, prompts or links.
  function captionText(jobs, ms) {
    const c = { running: 0, blocked: 0, stale: 0, done: 0, failed: 0 };
    (jobs || []).forEach(j => {
      if (!j) return;
      if (j.state === 'finished') { if (j.exit_code === 0) c.done++; else c.failed++; }
      else if (j.state === 'stale') c.stale++;
      else if (j.activity === 'blocked') c.blocked++;
      else c.running++;
    });
    const parts = ['running', 'blocked', 'stale', 'done', 'failed'].filter(k => c[k]).map(k => c[k] + ' ' + k);
    return 'kr office - ' + stamp(new Date(ms)) + ' - ' + (parts.length ? parts.join(', ') : 'no jobs');
  }

  function inSeason(ms, forced) {   // December lights: 1 December to 6 January
    if (forced === 'december') return true;
    const d = new Date(ms);
    return d.getMonth() === 11 || (d.getMonth() === 0 && d.getDate() <= 6);
  }

  // GIF: a fixed 6 by 6 by 6 colour cube (216 colours), no dithering, LZW coded, looping.
  const LV = new Uint8Array(256);
  for (let i = 0; i < 256; i++) LV[i] = Math.round(i * 5 / 255);
  function quantize(rgba, count) {
    const out = new Uint8Array(count);
    for (let p = 0, q = 0; p < count; p++, q += 4) out[p] = LV[rgba[q]] * 36 + LV[rgba[q + 1]] * 6 + LV[rgba[q + 2]];
    return out;
  }
  function lzw(px, push) {   // min code size 8; push(byte)
    let size = 9, next = 258, cur = 0, bits = 0, dict = new Map();
    const put = code => { cur |= code << bits; bits += size; while (bits >= 8) { push(cur & 255); cur >>>= 8; bits -= 8; } };
    put(256);
    let prefix = px[0];
    for (let i = 1; i < px.length; i++) {
      const k = px[i], key = (prefix << 8) | k, hit = dict.get(key);
      if (hit !== undefined) { prefix = hit; continue; }
      put(prefix);
      if (next > (1 << size) - 1 && size < 12) size++;
      if (next < 4096) dict.set(key, next++);
      else { put(256); dict = new Map(); next = 258; size = 9; }
      prefix = k;
    }
    put(prefix);
    if (next > (1 << size) - 1 && size < 12) size++;
    put(257);
    if (bits > 0) push(cur & 255);
  }
  function encodeGif(frames, w, h, delayCs) {   // frames: Uint8Array of palette indexes, w*h each
    const out = [];
    const u16 = n => out.push(n & 255, (n >> 8) & 255);
    'GIF89a'.split('').forEach(ch => out.push(ch.charCodeAt(0)));
    u16(w); u16(h); out.push(0xf7, 0, 0);
    for (let i = 0; i < 256; i++) out.push(i < 216 ? Math.floor(i / 36) * 51 : 0, i < 216 ? (Math.floor(i / 6) % 6) * 51 : 0, i < 216 ? (i % 6) * 51 : 0);
    out.push(0x21, 0xff, 11); 'NETSCAPE2.0'.split('').forEach(ch => out.push(ch.charCodeAt(0))); out.push(3, 1, 0, 0, 0);
    frames.forEach(px => {
      out.push(0x21, 0xf9, 4, 0, delayCs & 255, (delayCs >> 8) & 255, 0, 0);
      out.push(0x2c); u16(0); u16(0); u16(w); u16(h); out.push(0, 8);
      const data = []; lzw(px, b => data.push(b));
      for (let i = 0; i < data.length; i += 255) { const n = Math.min(255, data.length - i); out.push(n); for (let k = 0; k < n; k++) out.push(data[i + k]); }
      out.push(0);
    });
    out.push(0x3b);
    return new Uint8Array(out);
  }

  let front = null;
  krOffice.register({
    name: NAME,
    drawFront(ctx, t) { if (front) front(ctx, t); },
    testing: { captionText, inSeason, encodeGif, quantize, KONAMI },
    init(api) {
      const th = api.theme;
      let masterOn = api.prefs.get('share', true) !== false;
      let eggsOn = api.prefs.get('share-eggs', true) !== false;
      let lights = false, partyEnd = 0, konamiAt = 0, recording = null, roleCols = [];
      const eggs = () => masterOn && eggsOn;
      const bulbCols = [th.bad, th.warn, th.good, th.info];
      const partyCols = [th.bad, th.warn, th.accent, th.good, th.info, th.blocked];

      api.css(
        '.kro-share p { margin: 0 0 8px; font-size: 12px; color: ' + th.muted + '; }' +
        '.kro-share .row { display: flex; gap: 8px; flex-wrap: wrap; margin: 8px 0; }' +
        '.kro-share label { display: flex; gap: 6px; align-items: center; margin: 4px 0; font-size: 12px; }' +
        '.kro-share .st { min-height: 2.6em; font-size: 12px; color: ' + th.good + '; overflow-wrap: anywhere; }' +
        '#bShare.rec { outline: 2px solid ' + th.bad + '; }');

      /* ------------------------------------------------ the button in the filter bar */
      const live = api.el('div', { className: 'sr', role: 'status', 'aria-live': 'polite' });
      document.body.appendChild(live);
      const say = msg => { live.textContent = msg; };
      const btn = api.el('button', { id: 'bShare', type: 'button', text: 'share',
        title: 'Save the office as a PNG with a caption, or record a 5 second GIF' });
      const anchor = document.getElementById('bNotify'), bar = document.getElementById('filters');
      if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(btn, anchor.nextSibling); else if (bar) bar.appendChild(btn);
      const label = () => {
        btn.textContent = recording ? 'stop (' + recording.left + ' s)' : masterOn ? 'share' : 'share: off';
        btn.classList.toggle('rec', !!recording);
      };
      label();
      btn.addEventListener('click', () => { try { if (recording) finishGif(); else openPanel(); } catch (e) { say('share failed: ' + (e && e.message)); } });
      api.on('pref', e => {
        if (e.key === 'share') masterOn = e.value !== false;
        else if (e.key === 'share-eggs') eggsOn = e.value !== false;
        else return;
        if (!eggs() && partyEnd) stopParty('Party mode is off.');
        label();
      });

      /* ------------------------------------------------ saving files */
      const cv = () => document.getElementById('cv');
      function download(blob, name) {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = name;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      }
      function savePng(setStatus) {
        const c = cv();
        if (!c || !c.width) { setStatus('There is no picture to save yet.'); return; }
        const now = api.now(), caption = captionText(api.jobs(), now);
        const k = c.width / W, capH = Math.max(14, Math.round(22 * k));
        const out = document.createElement('canvas');
        out.width = c.width; out.height = c.height + capH;
        const x = out.getContext('2d');
        x.imageSmoothingEnabled = false;
        x.fillStyle = th.panel; x.fillRect(0, 0, out.width, out.height);
        x.drawImage(c, 0, 0);
        x.fillStyle = th.ink; x.textBaseline = 'middle';
        x.font = Math.max(9, Math.round(11 * k)) + 'px monospace';
        x.fillText(caption, Math.round(8 * k), c.height + capH / 2);
        out.toBlob(blob => {
          if (!blob) { setStatus('The browser could not make a PNG.'); return; }
          const name = 'kr-office-' + fileStamp(new Date(now)) + '.png';
          download(blob, name);
          setStatus('Saved ' + name + '. Caption: ' + caption);
        }, 'image/png');
      }
      function startGif(setStatus) {
        const c = cv();
        if (!c || !c.width) { setStatus('There is no picture to record yet.'); return; }
        const tmp = document.createElement('canvas'); tmp.width = GIF_W; tmp.height = GIF_H;
        const x = tmp.getContext('2d', { willReadFrequently: true });
        x.imageSmoothingEnabled = true; x.imageSmoothingQuality = 'high';
        recording = { frames: [], left: GIF_SECONDS, ticks: 0, timer: 0 };
        const rec = recording;
        rec.timer = setInterval(() => {
          try {
            x.drawImage(c, 0, 0, GIF_W, GIF_H);
            rec.frames.push(quantize(x.getImageData(0, 0, GIF_W, GIF_H).data, GIF_W * GIF_H));
            rec.ticks++;
            rec.left = Math.max(0, GIF_SECONDS - Math.floor(rec.ticks / GIF_FPS));
            label();
            if (rec.ticks >= GIF_SECONDS * GIF_FPS) finishGif();
          } catch (e) { clearInterval(rec.timer); recording = null; label(); say('Recording failed: ' + (e && e.message)); }
        }, 1000 / GIF_FPS);
        label(); say('Recording a GIF for ' + GIF_SECONDS + ' seconds. Press the button again to stop.');
      }
      function finishGif() {
        const rec = recording; if (!rec) return;
        clearInterval(rec.timer); recording = null; label();
        if (!rec.frames.length) { say('Nothing was recorded.'); return; }
        const caption = captionText(api.jobs(), api.now());
        // encode one frame per timer tick would be gentler, but 25 small frames take well under a second
        const bytes = encodeGif(rec.frames, GIF_W, GIF_H, Math.round(100 / GIF_FPS));
        const name = 'kr-office-' + fileStamp(new Date(api.now())) + '.gif';
        download(new Blob([bytes], { type: 'image/gif' }), name);
        say('Saved ' + name + ' (' + rec.frames.length + ' frames, ' + Math.round(bytes.length / 1024) + ' KB). ' + caption);
      }

      /* ------------------------------------------------ the dialog */
      function openPanel() {
        const dialog = api.panel.open({ title: 'Share the office', build(el) {
          const status = api.el('div', { className: 'st', role: 'status', 'aria-live': 'polite' });
          const setStatus = s => { status.textContent = s; };
          const png = api.el('button', { type: 'button', text: 'save PNG', disabled: !masterOn,
            title: 'The office canvas with a caption (time and counts)', on: { click: () => savePng(setStatus) } });
          const gif = api.el('button', { type: 'button', text: 'record GIF (' + GIF_SECONDS + ' s)', disabled: !masterOn,
            title: 'Records the next ' + GIF_SECONDS + ' seconds, then saves them',
            on: { click: () => { dialog.close(); startGif(setStatus); } } });
          const box = (key, text, on, after) => api.el('label', {}, [api.el('input', { type: 'checkbox', checked: on, 'aria-label': text,
            on: { change: ev => { api.prefs.set(key, !!ev.target.checked); if (after) after(); } } }), text]);
          el.className += ' kro-share';
          el.appendChild(api.el('p', { text: 'Saves what the office canvas shows: the characters and their short ids, not the boards or any prompt, log or link. The caption has the time and the job counts.' }));
          el.appendChild(api.el('div', { className: 'row' }, [png, gif]));
          el.appendChild(status);
          el.appendChild(box('share', 'Share tools and easter eggs on', masterOn, () => { png.disabled = gif.disabled = !masterOn; }));
          el.appendChild(box('share-eggs', 'Easter eggs: party mode and seasonal lights', eggsOn));
        } });
      }

      /* ------------------------------------------------ easter eggs */
      function stopParty(msg) { partyEnd = 0; say(msg || 'Party mode is over.'); }
      function startParty() { partyEnd = api.now() + PARTY_MS; say('Party mode on.'); }
      document.addEventListener('keydown', ev => {
        try {
          if (ev.ctrlKey || ev.metaKey || ev.altKey || typeof ev.key !== 'string') return;
          const tg = ev.target;
          if (tg && (tg.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(tg.tagName))) { konamiAt = 0; return; }
          const k = ev.key.toLowerCase();
          if (k === KONAMI[konamiAt]) konamiAt++; else konamiAt = k === KONAMI[0] ? 1 : 0;
          if (konamiAt < KONAMI.length) return;
          konamiAt = 0;
          if (!eggs()) return;
          if (partyEnd) stopParty(); else startParty();
        } catch (e) { konamiAt = 0; }
      });
      api.on('tick', e => {
        roleCols = e.jobs.slice(0, MAX_DANCERS).map(j => th.roles[j.role] || th.accent);
        lights = inSeason(e.now, api.flag('season'));
      });
      lights = inSeason(api.now(), api.flag('season'));

      // the garland: the wire sags between pegs 100 logical pixels apart, a bulb every BULB_STEP
      const wire = [], bulbs = [];
      for (let x = 0; x < W; x += 3) wire.push(x, 1 + Math.round(3 * Math.sin(Math.PI * ((x % 100) / 100))));
      for (let x = 6; x < W; x += BULB_STEP) bulbs.push(x, 2 + Math.round(3 * Math.sin(Math.PI * ((x % 100) / 100))));

      function drawLights(ctx, t) {
        for (let i = 0; i < wire.length; i += 2) api.rect(wire[i], wire[i + 1], 3, 1, th.muted);
        const phase = Math.floor(t * 2);
        for (let i = 0, n = 0; i < bulbs.length; i += 2, n++) {
          const on = (n + phase) % 3 !== 0, col = bulbCols[n % bulbCols.length], x = bulbs[i], y = bulbs[i + 1];
          if (on) { ctx.globalAlpha = 0.3; api.rect(x - 2, y - 1, 6, 6, col); ctx.globalAlpha = 1; }
          api.rect(x, y + 1, 2, 3, on ? col : th.stale);
        }
      }

      function drawParty(ctx, t) {
        const cols = partyCols, beat = Math.floor(t * 2);
        ctx.globalAlpha = 0.1; api.rect(0, 0, W, H, cols[beat % cols.length]); ctx.globalAlpha = 1;
        // light beams from the ceiling
        ctx.globalAlpha = 0.15;
        for (let i = 0; i < 6; i++) {
          const x0 = 100 + i * 200, dx = Math.round(Math.sin(t * 1.3 + i * 1.7) * 130);
          ctx.fillStyle = cols[(i + beat) % cols.length];
          ctx.beginPath(); ctx.moveTo(x0, 8); ctx.lineTo(x0 + dx - 26, 384); ctx.lineTo(x0 + dx + 26, 384); ctx.closePath(); ctx.fill();
        }
        // a dance floor of flashing tiles under the dancers
        ctx.globalAlpha = 0.35;
        for (let r = 0; r < 2; r++) for (let k = 0; k < 36; k++) api.rect(44 + k * 16, 366 + r * 9, 16, 9, cols[(k + r + Math.floor(t * 3)) % cols.length]);
        ctx.globalAlpha = 1;
        // the mirror ball
        api.rect(478, 40, 1, 10, th.muted);   // hangs from the back wall, on the wall between the boardroom and the QA lab
        for (let cy = 0; cy < 5; cy++) for (let cx = 0; cx < 5; cx++) {
          if ((cx === 0 || cx === 4) && (cy === 0 || cy === 4)) continue;
          api.rect(473 + cx * 2, 50 + cy * 2, 2, 2, (cx + cy + Math.floor(t * 4)) & 1 ? th.paper : th.stale);
        }
        for (let i = 0; i < 8; i++) {
          const a = t * 2 + i * 0.785, r = 14 + (i & 1) * 6;
          api.rect(Math.round(478 + Math.cos(a) * r), Math.round(55 + Math.sin(a) * r * 0.7), 2, 2, i & 1 ? th.accent : th.paper);
        }
        // one dancer per job (at most MAX_DANCERS), standing on the dance floor
        for (let i = 0; i < roleCols.length; i++) {
          const f = Math.floor(t * 6) + i, up = f & 1, x = 62 + i * 27, y = 380 - up, col = roleCols[i];
          api.rect(x - 3, y - 4, 2, 4 - up, th.paperInk); api.rect(x + 1, y - 4, 2, 3 + up, th.paperInk);
          api.rect(x - 3, y - 10, 6, 6, col);
          api.rect(x - 3, y - 16, 6, 5, th.accent); api.rect(x - 3, y - 17, 6, 2, th.paperInk);
          if (up) { api.rect(x - 5, y - 15, 2, 6, col); api.rect(x - 5, y - 16, 2, 1, th.accent); api.rect(x + 3, y - 9, 2, 4, col); }
          else { api.rect(x + 3, y - 15, 2, 6, col); api.rect(x + 3, y - 16, 2, 1, th.accent); api.rect(x - 5, y - 9, 2, 4, col); }
        }
        // confetti: positions come from the time, nothing is stored
        for (let i = 0; i < 36; i++) {
          api.rect(Math.round((i * 97) % W + Math.sin(t * 2 + i) * 6), Math.round((t * 50 + i * 37) % H), 2, 2, cols[(i + beat) % cols.length]);
        }
      }

      front = function (ctx, t) {
        if (!eggs() || document.hidden) return;
        if (lights) drawLights(ctx, t);
        if (partyEnd) { if (api.now() > partyEnd) stopParty(); else drawParty(ctx, t); }
      };
    },
    // no room of its own: it works on the whole office
  });
})();
