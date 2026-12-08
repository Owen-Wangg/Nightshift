'use strict';
(function () {
const SCRIPT_NONCE = (document.currentScript && document.currentScript.nonce) || '';
const W = 800, H = 480;   // logical size of the office; SC device pixels per logical pixel
let SC = 2, DPR = 1;
const params = new URLSearchParams(location.search);
// The server writes the token into this meta tag when it serves "/", so a cookie-only reload works too.
const metaToken = (document.querySelector('meta[name="kr-token"]') || {}).content || '';
const TOKEN = metaToken.startsWith('__KR_') ? '' : metaToken;
if (params.has('token')) {
  params.delete('token');
  const rest = params.toString();
  history.replaceState(null, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
}
const DEMO = params.get('demo') === '1';
if (DEMO) document.title = 'kr office (DEMO data)';
const TTL = (DEMO && Number(params.get('ttl'))) || 600; // seconds a finished job stays
const motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
let REDUCED = motionQuery.matches;
if (motionQuery.addEventListener) motionQuery.addEventListener('change', e => { REDUCED = e.matches; });

const JOBS_LIMIT_MAX = 100;   // the server clamps to the same number
const JOBS_POLL_MS = 5000;   // the server caches /api/jobs for 5 s
const IDLE_POLL_MS = 20000;   // while no job runs or is blocked only a job started elsewhere can change the list (key r reads now)
const ROLES = ['ceo', 'board', 'dev', 'qa', 'research', 'ops'];
const ROLE_COL = { ceo: '#c0392b', board: '#8e6bbf', dev: '#3d8bd9', qa: '#3cb371', research: '#d9a441', ops: '#e67e22' };
const $ = id => document.getElementById(id);
const cv = $('cv');
const ctx = cv.getContext('2d');

/* ------------------------------------------------------------ API */
function api(path, etag) {   // etag: the last ETag of this path; an unchanged reply (304) resolves to null
  if (DEMO) return window.krDemo.api(path);
  const headers = { 'X-Kr-Token': TOKEN };
  if (etag) headers['If-None-Match'] = etag;
  return fetch(path, { headers, cache: 'no-store', signal: AbortSignal.timeout(20000) }).then(r => {
    if (r.status === 304) return null;
    if (!r.ok) {   // the server's one-line message (for example how to renew an AWS login) says more than the status
      return r.json().catch(() => ({})).then(body => {
        throw new Error(body && typeof body.error === 'string' && body.error ? body.error.slice(0, 300)
          : 'HTTP ' + r.status + ' for ' + path.split('?')[0].replace(/j\d{8}-\d{6}-[0-9a-f]{4,6}/, '<id>'));
      });
    }
    if (etag !== undefined) lastEtag = r.headers.get('ETag') || '';   // only the jobs poll asks for it
    return r.json();
  });
}
let lastEtag = '';   // the ETag of the reply api() resolved last

/* ------------------------------------------------------------ helpers */
function hashStr(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }
const SKINS = ['#f6d3b3', '#e9b88f', '#c98e63', '#9a6542', '#6e4430'];
const HAIRS = ['#2a1b12', '#5a3a22', '#a8672a', '#d8b45a', '#8a8a92', '#b83a2a', '#1e2a4a'];
function look(id) {
  const h = hashStr(id);
  return { skin: SKINS[h % 5], hair: HAIRS[(h >>> 3) % 7], hue: (h >>> 6) % 360, hue2: (h >>> 15) % 360, l: 40 + ((h >>> 24) % 14), h };
}
const hsl = (h, s, l) => 'hsl(' + h + ',' + s + '%,' + l + '%)';
let g = ctx; // drawing target: the main canvas, or the cached background while it is painted
let gray = false;   // finished jobs are drawn with desaturated colours
const grayCache = new Map();
const probe = document.createElement('canvas'); probe.width = probe.height = 1;
const pctx = probe.getContext('2d', { willReadFrequently: true });
function toGray(c) {
  let v = grayCache.get(c);
  if (!v) {
    pctx.clearRect(0, 0, 1, 1); pctx.fillStyle = c; pctx.fillRect(0, 0, 1, 1);
    const d = pctx.getImageData(0, 0, 1, 1).data;
    const l = Math.round(0.3 * d[0] + 0.59 * d[1] + 0.11 * d[2] * 1);
    v = 'rgb(' + l + ',' + l + ',' + l + ')';
    if (grayCache.size >= 2000) grayCache.clear();   // every job has its own colours: a tab left open for days must not grow without end
    grayCache.set(c, v);
  }
  return v;
}
function R(x, y, w, h, c) {
  g.fillStyle = gray ? toGray(c) : c;
  const x0 = Math.round(x * SC) / SC, y0 = Math.round(y * SC) / SC;   // snap to device pixels: crisp at any scale
  g.fillRect(x0, y0, Math.max(Math.round((x + w) * SC) / SC - x0, 1 / SC), Math.max(Math.round((y + h) * SC) / SC - y0, 1 / SC));
}
let fontCtx = null, fontSet = '';   // the font last set on a context: setting it again costs a parse
function setFont(target, size) {
  const f = 'bold ' + size + 'px ui-monospace, Menlo, Consolas, monospace';
  if (fontCtx === target && fontSet === f) return;
  target.font = f; fontCtx = target; fontSet = f;
}
function T(str, x, y, c, size, align) {
  setFont(g, size || 6);
  g.textAlign = align || 'center'; g.textBaseline = 'middle'; g.fillStyle = c; g.fillText(str, Math.round(x * SC) / SC, Math.round(y * SC) / SC);
}
function normRole(r) { return r === 'judge' ? 'board' : (ROLES.indexOf(r) >= 0 ? r : 'dev'); }
// What an exit code means (docs/troubleshooting.md has the full table). Short form for pins, long form for the panel.
const EXIT_SHORT = { 1: 'error', 2: 'not run', 3: 'no key', 4: 'setup', 5: 'not pushed', 6: 'guard', 124: 'timeout', 130: 'interrupted', 137: 'killed', 143: 'cancelled' };
const EXIT_LONG = { 0: 'finished', 1: 'the agent or the command returned an error', 2: 'kr-remote could not run it (see the log)', 3: 'no Kiro key (run kr keys)',
  4: 'workspace gone, guard agent missing or GitHub token problem', 5: 'commits were not pushed to your fork', 6: 'the guard did not start',
  124: 'the time limit was reached', 130: 'interrupted', 137: 'killed', 143: 'cancelled or stopped (SIGTERM)' };
function exitShort(code) { return code === null || code === undefined ? '' : (EXIT_SHORT[code] || (code > 128 && code < 160 ? 'signal ' + (code - 128) : '')); }
function exitLong(code) { return code === null || code === undefined ? '' : (EXIT_LONG[code] || (code > 128 && code < 160 ? 'got signal ' + (code - 128) : 'the agent or command exited with ' + code)); }
// What to do next for a failed job (docs/troubleshooting.md, "Job exit codes"). Plain text, no links.
const EXIT_NEXT = { 1: 'read the end of the log (kr logs); the agent or the command failed', 2: 'the error: line in kr logs says why kr-remote could not run it',
  3: 'run kr keys, then kr doctor', 4: 'kr logs tells the cause: a gone workspace (start a new kr run), a missing kr-guard agent (kr admin build-image, kr upgrade) or the GitHub token (kr keys, kr doctor)',
  5: 'the work is not on your fork: kr resume this job and ask the agent to push, or kr fetch it; see the saved work row', 6: 'run.sh refused to start the guard: see the [guard] ERROR line in kr logs; kr admin build-image, kr upgrade',
  124: 'the time limit was reached: split the task, or kr resume and continue' };
function exitNext(code) { return code === null || code === undefined || code === 0 ? '' : (EXIT_NEXT[code] || (code > 128 && code < 160 ? 'the job got signal ' + (code - 128) + '; kr logs shows the end of the log' : '')); }
function stateKey(j) {   // running, blocked, done, failed or stale: what the filter and the notifications use
  if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'failed';
  if (j.state === 'stale') return 'stale';
  return j.activity === 'blocked' ? 'blocked' : 'running';
}
function fmtDur(s) {
  if (s === null || s === undefined || !isFinite(s)) return '-';
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return h ? h + 'h ' + m + 'm' : (m ? m + 'm ' + x + 's' : x + 's');
}

/* ------------------------------------------------------------ slots */
const SLOTS = [];
function addSlot(pool, x, y, w, desk) { SLOTS.push({ pool, x, y, w, desk: desk !== false, occ: null }); }
addSlot('ceo', 88, 208, 70);
for (let i = 0; i < 7; i++) addSlot('board', 214 + i * 38, 196, 38);
// Desk rows are 45 px apart. A desk overlay (label, status icon, interns) sits side by side in the band
// DESK_OVERLAY.top..bottom below the slot's y, so it must stay shorter than that pitch.
const DESK_ROWS = [312, 357, 402, 447], DESK_OVERLAY = { top: 10, bottom: 32 };
DESK_ROWS.slice(0, 3).forEach(y => [58, 160, 262, 364, 466].forEach(x => addSlot('dev', x, y, 40)));
[58, 160, 262, 364, 466].forEach(x => addSlot('hot', x, DESK_ROWS[3], 36));
[546, 628, 710].forEach(x => addSlot('qa', x, 212, 54));
addSlot('research', 650, 338, 46); addSlot('research', 744, 338, 46);
addSlot('ops', 650, 452, 48); addSlot('ops', 744, 452, 48);
for (let i = 0; i < 9; i++) addSlot('lobby', 548 + (i % 3) * 14, 372 + Math.floor(i / 3) * 24, 0, false);
const DOOR = { x: 560, y: 478 };
const LOBBY_SLOTS = SLOTS.filter(s => s.pool === 'lobby'), LOBBY_LABEL_X = 560, LOBBY_LABEL_TOP = 376, LOBBY_LABEL_PITCH = 10;
function claimSlot(role) {
  for (const pool of [role, 'hot', 'lobby']) {
    const s = SLOTS.find(s => s.pool === pool && !s.occ);
    if (s) return s;
  }
  return null;
}

/* ------------------------------------------------------------ state */
const chars = new Map();     // id -> character
const left = new Set();      // ids that already walked out
let developer = '-', lastOk = 0, apiError = null, firstSync = true;
let jobTotal = 0, jobLimit = 0, jobsStale = false;   // jobs on the server, the limit asked for (0 = the server's), and a failed poll with old data
let selected = null;
const jobsById = new Map();   // every job from the last poll, with or without a character

function sync(jobs) {
  jobsById.clear(); jobs.forEach(j => jobsById.set(j.id, j));
  const seen = new Set(jobs.map(j => j.id));
  left.forEach(id => { if (!seen.has(id)) left.delete(id); });   // only the ids still listed need remembering
  const now = performance.now();
  jobs.slice().sort((a, b) => (a.id < b.id ? -1 : 1)).forEach(job => {
    let c = chars.get(job.id);
    if (!c) {
      if (left.has(job.id)) return;
      const slot = claimSlot(normRole(job.role));
      if (!slot) return;
      slot.occ = job.id;
      const L = look(job.id);
      c = { id: job.id, job, L, slot, x: firstSync || REDUCED ? slot.x : DOOR.x, y: firstSync || REDUCED ? slot.y : DOOR.y,
            tx: slot.x, ty: slot.y, walking: false, leaving: false, fin: 0, ph: (L.h % 628) / 100 };
      chars.set(job.id, c);
    } else {
      c.job = job;
      if (c.leaving && job.state !== 'finished') {   // the job came back (a partial listing): bring it back to a desk
        const slot = claimSlot(normRole(job.role));
        if (slot) { slot.occ = job.id; c.slot = slot; c.leaving = false; c.tx = slot.x; c.ty = slot.y; }
      }
    }
    if (job.state === 'finished' && !c.fin) c.fin = now;
  });
  chars.forEach(c => { if (!seen.has(c.id)) leave(c); });
  firstSync = false;
  order = jobs.map(j => j.id).filter(id => chars.has(id));
}
let order = [];
function leave(c) {
  if (c.leaving) return;
  c.leaving = true;
  if (c.slot) { c.slot.occ = null; c.slot = null; }
  c.tx = DOOR.x; c.ty = DOOR.y + 6;
  if (REDUCED) { chars.delete(c.id); left.add(c.id); }
}
function updateChars(dt) {
  const now = performance.now();
  chars.forEach(c => {
    if (!c.leaving && c.fin && now - c.fin > TTL * 1000) leave(c);
    const dx = c.tx - c.x, dy = c.ty - c.y, d = Math.hypot(dx, dy);
    if (d > 1) {
      const st = Math.min(d, 55 * dt);
      c.x += dx / d * st; c.y += dy / d * st; c.walking = true;
    } else { c.x = c.tx; c.y = c.ty; c.walking = false; if (c.leaving) { chars.delete(c.id); left.add(c.id); } }
  });
}

/* ------------------------------------------------------------ background */
const bg = document.createElement('canvas');
function paintBackground() {
  const b = bg.getContext('2d');
  g = b; gray = false;
  b.setTransform(SC, 0, 0, SC, 0, 0);
  b.clearRect(0, 0, W, H);
  const rc = (x, y, w, h, c) => R(x, y, w, h, c);
  // wooden floor
  for (let y = 130; y < H; y += 8) {
    for (let x = -((y / 8 % 3) * 20); x < W; x += 60) {
      const v = hashStr(x + ',' + y) % 5;
      rc(x, y, 59, 7, ['#c68b52', '#bf834b', '#cb9358', '#b97c45', '#c48850'][v]);
      rc(x, y + 7, 60, 1, '#8f5f33'); rc(x + 59, y, 1, 8, '#8f5f33');
      rc(x + 6 + v * 7, y + 3, 9, 1, '#00000010');
    }
  }
  // top wall (boards hang here)
  rc(0, 0, W, 130, '#5b4a68');
  for (let x = 0; x < W; x += 16) rc(x, 0, 1, 124, '#00000014');
  rc(0, 124, W, 6, '#3a2c46'); rc(0, 123, W, 1, '#7a6a8a');
  // CEO office carpet
  rc(0, 130, 170, 140, '#7a2f3b'); for (let x = 0; x < 170; x += 4) rc(x, 130, 2, 140, '#00000012');
  rc(24, 166, 128, 96, '#9a4150'); rc(27, 169, 122, 90, '#8a3646');
  // boardroom floor
  rc(172, 130, 308, 140, '#a9b4c2');
  for (let y = 130; y < 270; y += 8) for (let x = 172 + ((y / 8) % 2) * 8; x < 480; x += 16) rc(x, y, 8, 8, '#b4bfcc');
  rc(196, 176, 270, 5, '#00000018');
  rc(194, 207, 268, 4, '#0000002a');
  // QA lab floor
  rc(480, 130, 320, 140, '#d5dde2');
  for (let y = 130; y < 270; y += 8) for (let x = 480 + ((y / 8) % 2) * 8; x < 800; x += 16) rc(x, y, 8, 8, '#c4ced5');
  // dev floor mats
  DESK_ROWS.forEach(y => [58, 160, 262, 364, 466].forEach(x => rc(x - 46, y - 14, 92, 36, '#00000012')));
  rc(0, 272, 530, 3, '#00000020');
  // library carpet
  rc(590, 270, 210, 106, '#2f5a45'); for (let y = 270; y < 376; y += 4) rc(590, y, 210, 1, '#00000014');
  // ops floor
  rc(590, 376, 210, 104, '#3c434d'); for (let y = 376; y < 480; y += 8) rc(590, y, 210, 1, '#2d333b'); for (let x = 590; x < 800; x += 8) rc(x, 376, 1, 104, '#2d333b');
  // lobby rug and door
  rc(536, 360, 50, 120, '#6a4a34'); rc(539, 363, 44, 114, '#7a5640');
  rc(536, 476, 48, 4, '#2a2230'); rc(540, 478, 40, 2, '#5a3a2a');
  // dividers (low walls with gaps)
  rc(168, 130, 4, 90, '#3a2c46'); rc(168, 250, 4, 20, '#3a2c46');
  rc(478, 130, 4, 60, '#3a2c46'); rc(478, 222, 4, 48, '#3a2c46');
  rc(586, 270, 4, 70, '#3a2c46'); rc(586, 372, 4, 108, '#3a2c46');
  rc(590, 372, 80, 4, '#3a2c46'); rc(700, 372, 100, 4, '#3a2c46');
  rc(0, 0, 4, H, '#4a3b57'); rc(W - 4, 0, 4, H, '#4a3b57'); rc(0, H - 4, 536, 4, '#4a3b57'); rc(584, H - 4, W - 584, 4, '#4a3b57');
  // CEO bookshelf + window
  rc(8, 136, 44, 24, '#4b2e1a'); for (let i = 0; i < 2; i++) { rc(10, 138 + i * 11, 40, 9, '#2e1b0f'); for (let k = 0; k < 9; k++) rc(11 + k * 4.4, 139 + i * 11, 3, 7, hsl(hashStr('bk' + i + k) % 360, 55, 50)); }
  rc(118, 136, 40, 24, '#9fd0f0'); rc(118, 136, 40, 2, '#fff8'); rc(137, 136, 2, 24, '#e8e0d0'); rc(118, 147, 40, 2, '#e8e0d0');
  // projector screen in boardroom
  rc(250, 134, 140, 26, '#eef0f2'); rc(250, 134, 140, 1, '#999'); for (let i = 0; i < 4; i++) rc(258, 139 + i * 4.8, 50 + (i % 2) * 40, 1.8, '#7a8fb0');
  rc(340, 142, 36, 12, '#7bc4a0');
  // coffee machine in QA
  rc(486, 136, 30, 22, '#6b4a30'); rc(488, 134, 26, 16, '#2b2f36'); rc(492, 138, 8, 6, '#7ec8e3'); rc(504, 139, 6, 3, '#e74c3c');
  rc(493, 150, 6, 6, '#fff'); rc(494, 151, 4, 3, '#6b3b1a');
  // QA lab whiteboard / test rack
  rc(560, 134, 100, 22, '#7b6a58'); rc(562, 136, 96, 18, '#f4f6f8');
  rc(566, 141, 30, 2, '#3cb371'); rc(566, 146, 50, 2, '#e74c3c'); rc(620, 140, 30, 10, '#00000008');
  // plants
  const plants = [[176, 262], [8, 262], [474, 262], [792, 262], [584, 266], [584, 440], [530, 466], [794, 474], [160, 466]];
  plants.forEach(p => {
    rc(p[0] - 4, p[1] - 3, 8, 7, '#a0522d'); rc(p[0] - 5, p[1] - 4, 10, 2, '#b8693a');
    rc(p[0] - 5, p[1] - 12, 4, 9, '#2e8b3a'); rc(p[0] + 1, p[1] - 12, 4, 9, '#3aa04a'); rc(p[0] - 2, p[1] - 15, 4, 10, '#46b857');
  });
  // library shelves
  rc(598, 274, 196, 24, '#4b2e1a');
  for (let sh = 0; sh < 2; sh++) { rc(600, 276 + sh * 11, 192, 9, '#2e1b0f'); for (let k = 0; k < 40; k++) { const hh = 5 + (hashStr('s' + sh + k) % 4); rc(601 + k * 4.75, 285 + sh * 11 - hh, 3.6, hh, hsl(hashStr('b' + sh + k) % 360, 50, 48)); } }
  // server racks
  for (let i = 0; i < 7; i++) {
    const x = 604 + i * 27;
    rc(x, 380, 22, 36, '#1d2127'); rc(x + 1, 381, 20, 34, '#2b3139');
    for (let u = 0; u < 6; u++) { rc(x + 2, 383 + u * 5.2, 18, 4, '#3a424d'); rc(x + 3, 384 + u * 5.2, 2, 2, '#444'); }
  }
  // room signs
  T('CEO CORNER OFFICE', 88, 168, '#ffd58a', 6);
  T('BOARDROOM', 178, 141, '#4a3b57', 5.5, 'left');
  T('QA LAB', 640, 168, '#4d6a78', 6);
  T('DEV OPEN SPACE', 160, 281, '#6b4a30', 6);
  T('HOT DESKS', 28, 431, '#6b4a30', 5);
  T('RESEARCH LIBRARY', 596, 304, '#a8d8b8', 5, 'left');
  T('OPS', 695, 423, '#9fb3c8', 6);
  T('LOBBY', 561, 366, '#e8d8c0', 5);
  b.setTransform(1, 0, 0, 1, 0, 0);
  g = ctx;
}
/* ------------------------------------------------------------ sprites */
function drawChair(x, y) { R(x - 7, y - 6, 14, 12, '#3a3040'); R(x - 6, y - 5, 12, 10, '#554660'); }

function drawDesk(s, c, t) {
  const x = s.x, y = s.y, w = s.w;
  const role = s.pool;
  if (!s.desk) return;
  const act = c && c.job.activity;
  const x0 = x - w / 2;
  if (role === 'ceo') {
    R(x0, y - 3, w, 15, '#5a3520'); R(x0, y - 3, w, 3, '#7a4a2c'); R(x0 + 2, y + 8, w - 4, 4, '#3f2414');
    R(x0 + 4, y - 7, 12, 5, '#222'); R(x0 + 5, y - 6, 10, 3, act === 'tool' && !REDUCED && Math.floor(t * 4) % 2 ? '#8fd' : '#4a8');
    R(x0 + w - 12, y - 8, 3, 6, '#ffd54a'); R(x0 + w - 14, y - 9, 7, 3, '#e8c22a');
    R(x - 9, y + 1, 18, 3, '#d9a441'); T('CEO', x, y + 2.5, '#3a2410', 4);
    R(x - 6, y + 5, 12, 2, '#00000030');
  } else if (role === 'board') {
    R(x0, y - 3, w + 1, 14, '#6a3f24'); R(x0, y - 3, w + 1, 3, '#8a5632'); R(x0, y + 8, w + 1, 3, '#4a2a16');
    const id = c ? c.job.short : '';
    R(x - 8, y + 1, 16, 6, '#e8c85a'); R(x - 7, y + 2, 14, 4, '#f6e08a'); T(String(id).slice(0, 4), x, y + 4.2, '#4a3410', 4.5);
    if (c) { R(x + 8, y - 1, 6, 2, '#7a4a2c'); R(x + 11, y - 4, 3, 5, '#3a2410'); }
  } else if (role === 'qa') {
    R(x0, y - 3, w, 14, '#aeb8c0'); R(x0, y - 3, w, 3, '#d6dde2'); R(x0, y + 8, w, 3, '#7a858e');
    R(x0 + 4, y - 11, 18, 10, '#222'); R(x0 + 5, y - 10, 16, 8, '#0f1a14');
    const bars = c && act === 'failed' ? '#e74c3c' : '#4cd97b';
    for (let i = 0; i < 5; i++) { const hh = 2 + ((Math.floor(t * 3) + i * 3) % 5) * (REDUCED ? 0 : 1) + (REDUCED ? i % 4 : 0); R(x0 + 6 + i * 3, y - 3 - hh, 2, hh, bars); }
    R(x0 + w - 12, y - 8, 4, 7, '#a8d8f0'); R(x0 + w - 8, y - 6, 3, 5, '#f0a8d8');
  } else if (role === 'research') {
    R(x0, y - 3, w, 14, '#7a5a3a'); R(x0, y - 3, w, 3, '#9a7a52'); R(x0, y + 8, w, 3, '#5a4028');
    const bh = hashStr(c ? c.id : 'x');
    for (let i = 0; i < 4; i++) R(x0 + 3 + (i % 2), y - 5 - i * 3, 12 - (i % 3) * 2, 3, hsl((bh >>> (i * 4)) % 360, 55, 45));
    R(x0 + w - 12, y - 8, 9, 6, '#222'); R(x0 + w - 11, y - 7, 7, 4, '#9ad');
  } else if (role === 'ops') {
    R(x0, y - 3, w, 14, '#4a525c'); R(x0, y - 3, w, 3, '#6a737e'); R(x0, y + 8, w, 3, '#2d333b');
    R(x0 + 4, y - 10, 16, 8, '#111'); R(x0 + 5, y - 9, 14, 6, '#0b2a14');
    for (let i = 0; i < 3; i++) R(x0 + 6, y - 8 + i * 2, 4 + ((Math.floor(t * 2) + i * 2) % 6) * (REDUCED ? 0 : 1) + (REDUCED ? 3 : 0), 1, '#5f5');
    for (let i = 0; i < 4; i++) R(x0 + w - 14 + i * 3, y - 1, 2, 2, (REDUCED || Math.floor(t * 2 + i) % 2) ? '#4cd97b' : '#e8a43a');
  } else {
    R(x0, y - 3, w, 14, '#d9b27a'); R(x0, y - 3, w, 3, '#ecca94'); R(x0, y + 8, w, 3, '#a98750');
    const on = act === 'tool' && !REDUCED && Math.floor(t * 5) % 2;
    R(x + 7, y - 11, 11, 9, '#222'); R(x + 8, y - 10, 9, 7, c ? (on ? '#9ef' : '#5bd') : '#223');
    if (c) R(x + 9, y - 8 + (on ? 1 : 0), 5, 1, '#fff');
    R(x - 9, y + 2, 14, 3, '#e8e8e8'); R(x - 8, y + 3, 12, 1, '#999');
    if (s.pool === 'hot') R(x - 6, y - 1, 5, 3, '#fff');
  }
}

function drawHands(c, t) {
  // hands on the desk, in front of the desk top edge
  const s = c.slot, act = c.job.activity;
  const sk = c.L.skin;
  if (act === 'tool' && !c.job.state.startsWith('fin')) {
    const a = REDUCED ? 0 : Math.floor(t * 8) % 2;
    R(s.x - 5, s.y + 2 + a, 3, 2, sk); R(s.x + 2, s.y + 2 + (1 - a), 3, 2, sk);
  } else R(s.x - 5, s.y + 2, 3, 2, sk), R(s.x + 2, s.y + 2, 3, 2, sk);
}

function drawPerson(c, t, seated) {
  const L = c.L, x = Math.round(c.x), y = Math.round(c.y), role = normRole(c.job.role), act = c.job.activity;
  const blinkP = (t * 0.7 + c.ph) % 4;
  const blink = !REDUCED && blinkP > 3.85;
  const dy = !REDUCED && Math.sin(t * 2.2 + c.ph) > 0.2 ? 1 : 0;       // breathing
  const stretch = act === 'done' && !REDUCED && ((t + c.ph) % 7) < 1.6;
  const walk = c.walking && !REDUCED ? Math.floor(t * 8) % 2 : 0;
  const base = hsl(L.hue, 50, L.l);
  let body = base, shirt = '#f5f5f5';
  if (role === 'ceo') body = hsl(L.hue2 % 40 + 215, 40, 22 + L.l % 8);
  else if (role === 'board') body = ['#2c2c34', '#3a2630', '#24323f', '#33302a'][L.h % 4];
  else if (role === 'qa') body = '#f2f2ee';
  else if (role === 'research') body = hsl(L.hue, 35, 38);
  else if (role === 'ops') body = hsl(L.hue2, 35, 35);
  // legs when standing
  if (!seated) {
    R(x - 4, y - 3, 4, 7 - walk, '#3b3b4a'); R(x, y - 3, 4, 7 - (1 - walk), '#3b3b4a');
    R(x - 5, y + 3 - walk, 5, 2, '#222'); R(x, y + 3 - (1 - walk), 5, 2, '#222');
  }
  // torso
  R(x - 5, y - 12 + dy, 10, 9 - dy, body);
  // arms
  if (stretch) { R(x - 8, y - 22, 3, 11, body); R(x + 5, y - 22, 3, 11, body); R(x - 8, y - 25, 3, 3, L.skin); R(x + 5, y - 25, 3, 3, L.skin); }
  else { R(x - 7, y - 11 + dy, 2, 7, body); R(x + 5, y - 11 + dy, 2, 7, body); if (!seated) { R(x - 7, y - 4 + dy, 2, 2, L.skin); R(x + 5, y - 4 + dy, 2, 2, L.skin); } }
  // role clothing
  if (role === 'ceo') { R(x - 2, y - 12 + dy, 4, 4, shirt); R(x - 1, y - 10 + dy, 2, 7, '#d62839'); R(x - 4, y - 12 + dy, 2, 3, '#14203a'); R(x + 2, y - 12 + dy, 2, 3, '#14203a'); }
  else if (role === 'board') { R(x - 2, y - 12 + dy, 4, 3, shirt); R(x - 1, y - 10 + dy, 2, 2, hsl(L.hue2, 60, 45)); }
  else if (role === 'dev') { R(x - 6, y - 13 + dy, 12, 3, hsl(L.hue, 50, L.l + 10)); R(x - 3, y - 10 + dy, 1, 4, '#fff'); R(x + 2, y - 10 + dy, 1, 4, '#fff'); R(x - 3, y - 6 + dy, 6, 3, hsl(L.hue, 50, L.l - 8)); }
  else if (role === 'qa') { R(x - 2, y - 12 + dy, 4, 9, hsl(L.hue, 45, 60)); R(x + 3, y - 9 + dy, 2, 2, '#9ad'); }
  else if (role === 'research') { R(x - 2, y - 12 + dy, 4, 9, '#f0e8d8'); for (let i = 0; i < 3; i++) R(x - 1, y - 10 + i * 3 + dy, 1, 1, '#6a5a3a'); }
  else if (role === 'ops') { R(x - 5, y - 12 + dy, 2, 9, '#ff8a1c'); R(x + 3, y - 12 + dy, 2, 9, '#ff8a1c'); R(x - 5, y - 8 + dy, 10, 1, '#e8e8a0'); }
  // head
  R(x - 4, y - 20 + dy, 8, 8, L.skin);
  const hairOn = role !== 'ops';
  if (hairOn) { R(x - 4, y - 21 + dy, 8, 3, L.hair); R(x - 5, y - 20 + dy, 1, 5, L.hair); R(x + 4, y - 20 + dy, 1, 5, L.hair); }
  // eyes
  if (blink) { R(x - 3, y - 16 + dy, 2, 1, '#222'); R(x + 1, y - 16 + dy, 2, 1, '#222'); }
  else { R(x - 3, y - 17 + dy, 2, 2, '#111'); R(x + 1, y - 17 + dy, 2, 2, '#111'); }
  R(x - 1, y - 13 + dy, 2, 1, '#a0524a');
  // role head gear
  if (role === 'dev') { R(x - 5, y - 23 + dy, 10, 2, '#222'); R(x - 6, y - 19 + dy, 2, 5, hsl(L.hue2, 70, 55)); R(x + 4, y - 19 + dy, 2, 5, hsl(L.hue2, 70, 55)); }
  if (role === 'research') { R(x - 4, y - 18 + dy, 3, 3, '#222'); R(x + 1, y - 18 + dy, 3, 3, '#222'); R(x - 3, y - 17 + dy, 1, 1, '#cfe8ff'); R(x + 2, y - 17 + dy, 1, 1, '#cfe8ff'); R(x - 1, y - 17 + dy, 2, 1, '#222'); }
  if (role === 'ops') { R(x - 5, y - 24 + dy, 10, 5, '#ffcc1a'); R(x - 6, y - 20 + dy, 12, 1, '#e0a800'); R(x - 1, y - 25 + dy, 2, 2, '#ffe066'); }
  if (role === 'ceo') { R(x - 4, y - 21 + dy, 8, 2, L.hair); }
  // held items
  if (role === 'qa') {
    R(x - 11, y - 10 + dy, 5, 7, '#9a6a3a'); R(x - 10, y - 9 + dy, 3, 5, '#fff'); R(x - 10, y - 8 + dy, 3, 1, '#9ad');
    R(x + 8, y - 8 + dy, 4, 4, '#cfe8ff'); R(x + 8, y - 8 + dy, 4, 1, '#333'); R(x + 8, y - 5 + dy, 4, 1, '#333'); R(x + 8, y - 8 + dy, 1, 4, '#333'); R(x + 11, y - 8 + dy, 1, 4, '#333'); R(x + 11, y - 4 + dy, 2, 3, '#333');
  }
  if (role === 'research' && !seated) { R(x + 6, y - 7, 8, 3, '#c0392b'); R(x + 6, y - 10, 8, 3, '#2e86c1'); R(x + 6, y - 13, 7, 3, '#27ae60'); }
  if (role === 'board' && !seated) { R(x + 7, y - 7, 6, 2, '#7a4a2c'); R(x + 10, y - 10, 3, 5, '#3a2410'); }
}

function drawIntern(x, y, col, t, ph) {
  const b = !REDUCED && Math.sin(t * 3 + ph) > 0.4 ? 1 : 0;
  R(x - 2, y - 4, 2, 4, '#333'); R(x, y - 4, 2, 4, '#333');
  R(x - 3, y - 9 + b, 6, 5, col); R(x - 2, y - 14 + b, 5, 5, '#f0c9a0'); R(x - 2, y - 15 + b, 5, 2, '#5a3a22');
  R(x - 1, y - 12 + b, 1, 1, '#111'); R(x + 1, y - 12 + b, 1, 1, '#111');
  R(x - 4, y - 8 + b, 1, 3, col); R(x + 3, y - 8 + b, 1, 3, col);
}

function drawIndicators(c, t, dx, atTop) {   // dx and atTop move the icons beside a desk label
  const job = c.job, act = job.activity, x = Math.round(c.x) + (dx || 0), y = Math.round(c.y);
  const top = atTop === undefined ? y - 30 : atTop;
  if (act === 'thinking' && job.state !== 'finished') {
    R(x + 5, top - 4, 17, 8, '#fff'); R(x + 3, top + 4, 2, 2, '#fff');
    const n = REDUCED ? 3 : (Math.floor(t * 2.5) % 4);
    for (let i = 0; i < 3; i++) R(x + 8 + i * 5, top - 1 + (i === n - 1 && !REDUCED ? -1 : 0), 2, 2, i < n ? '#444' : '#ccc');
  } else if (act === 'blocked') {
    const p = !REDUCED && Math.floor(t * 3) % 2;
    T('!', x - 9, top + (p ? -1 : 0), '#e02020', 11);
    // tiny stop sign
    const cx = x + 13, cy = top + 1;
    ctx.fillStyle = '#d62020'; ctx.beginPath();
    for (let i = 0; i < 8; i++) { const a = Math.PI / 8 + i * Math.PI / 4; ctx.lineTo(cx + Math.cos(a) * 6, cy + Math.sin(a) * 6); }
    ctx.closePath(); ctx.fill(); ctx.strokeStyle = '#fff'; ctx.lineWidth = 0.6; ctx.stroke();
    R(cx - 3, cy - 1, 6, 2, '#fff');
  } else if (act === 'done') {
    ctx.strokeStyle = '#1fbf4a'; ctx.lineWidth = 2; ctx.lineCap = 'square'; ctx.beginPath();
    ctx.moveTo(x + 6, top + 2); ctx.lineTo(x + 9, top + 5); ctx.lineTo(x + 15, top - 3); ctx.stroke();
  } else if (act === 'failed') {
    const cl = '#8a909a';
    R(x - 8, top - 4, 16, 6, cl); R(x - 5, top - 7, 9, 4, cl); R(x + 2, top - 6, 7, 4, '#9aa0aa');
    for (let i = 0; i < 4; i++) { const f = REDUCED ? i * 2 : (t * 14 + i * 5) % 9; R(x - 6 + i * 4, top + 3 + f, 1, 3, '#6aa8e0'); }
  }
  if (job.state === 'stale') T('zZ', x + 12, top + 2, '#e8c85a', 7);
}

function drawChar(c, t) {
  const seated = !!(c.slot && c.slot.desk && !c.walking);
  const fin = c.job.state === 'finished';
  if (seated) drawChair(c.slot.x, c.slot.y);
  ctx.save();
  gray = fin || c.job.state === 'stale';
  ctx.globalAlpha = (gray ? 0.85 : 1) * (filterActive() && !jobMatches(c.job) ? 0.25 : 1);   // characters the filter hides fade out
  drawPerson(c, t, seated);
  gray = false;
  ctx.restore();
  c.drawnSeated = seated;
}

const labelWidths = new Map();   // label text -> width of its box
function drawOverlay(c, t, idx) {
  const x = Math.round(c.x), y = Math.round(c.y);
  const charBase = c.slot && c.slot.desk ? c.slot.y + 13 : y + 8;
  // Lobby characters stand 14 px apart but a label is ~28 px wide, so their labels would cover each other:
  // stack them in one column instead (a 10 px pitch, one line each).
  const lobby = !!(c.slot && c.slot.pool === 'lobby' && !c.walking);
  const base = lobby ? LOBBY_LABEL_TOP + LOBBY_SLOTS.indexOf(c.slot) * LOBBY_LABEL_PITCH : charBase;
  const num = idx >= 0 && idx < 9 ? (idx + 1) + ' ' : '';
  const label = num + c.job.short + (c.job.role_source === 'inferred' ? '?' : '');
  let w = labelWidths.get(label);   // the width only depends on the text
  if (w === undefined) {
    if (labelWidths.size >= 500) labelWidths.clear();
    setFont(ctx, 5.5);
    w = Math.ceil(ctx.measureText(label).width) + 6; labelWidths.set(label, w);
  }
  const lx = lobby ? LOBBY_LABEL_X : x;
  R(lx - w / 2, base, w, 8, selected === c.id ? '#ffd58a' : '#1b1620cc');
  R(lx - w / 2, base, 2, 8, ROLE_COL[normRole(c.job.role)]);
  T(label, lx + 1, base + 4.3, selected === c.id ? '#1b1620' : '#f2ead8', 5.5);
  const sideBySide = !!(c.slot && c.slot.desk && (c.slot.pool === 'dev' || c.slot.pool === 'hot'));
  if (sideBySide) drawIndicators(c, t, Math.ceil(w / 2) + 9, base + 4);   // right of the label
  else drawIndicators(c, t);
  // interns
  const n = c.job.subagents | 0;
  if (n > 0 && !c.leaving) {
    const shown = Math.min(n, 3), iy = charBase + (sideBySide ? 14 : 20);
    const ox = sideBySide ? x - Math.ceil(w / 2) - 36 : x - 9;   // left of the label at a desk
    for (let i = 0; i < shown; i++) drawIntern(ox + i * 9, iy, hsl((c.L.hue2 + i * 70) % 360, 55, 50), t, i * 1.7 + c.ph);
    if (n > 3) T('+' + (n - 3), ox + 3 * 9 + 2, iy - 5, '#fff', 6);
  }
  if (selected === c.id) { ctx.strokeStyle = '#ffd58a'; ctx.lineWidth = 1; ctx.strokeRect(x - 10.5, y - 29.5, 21, 40); }
}

let bgReady = false;
const VACANT = {
  ceo: { x: 88, y: 246, lines: ['CEO: vacant', '(kr run --role ceo)'] },
  board: { x: 338, y: 236, lines: ['Board: vacant', '(kr run --role board)'] },
};
function drawVacantSign(role) {
  if (SLOTS.some(s => s.pool === role && s.occ)) return;
  const v = VACANT[role], w = 74, h = 17;
  R(v.x - w / 2 + 1, v.y - h / 2 + 1, w, h, '#0004');
  R(v.x - w / 2, v.y - h / 2, w, h, '#f3ead2'); R(v.x - w / 2, v.y - h / 2, w, 1.5, '#8a6f4a'); R(v.x - w / 2, v.y + h / 2 - 1.5, w, 1.5, '#8a6f4a');
  R(v.x - 1, v.y + h / 2, 2, 5, '#5a3a22');
  T(v.lines[0], v.x, v.y - 3.6, '#7a2020', 5.5); T(v.lines[1], v.x, v.y + 3.6, '#4a3b57', 4.6);
}
const drawItems = [], itemPool = [];
function render(t) {
  if (!bgReady) { paintBackground(); bgReady = true; }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.drawImage(bg, 0, 0);
  ctx.setTransform(SC, 0, 0, SC, 0, 0);
  g = ctx;
  const items = drawItems; items.length = 0;   // one array and its objects are reused by every frame
  let n = 0;
  const add = (y, kind, s, c) => {
    const i = itemPool[n] || (itemPool[n] = {});
    n++; i.y = y; i.kind = kind; i.s = s; i.c = c; items.push(i);
  };
  SLOTS.forEach(s => {
    if (!s.desk) return;
    add(s.y - 3, 0, s, null);
    add(s.y + 2, 1, s, s.occ && chars.get(s.occ));
  });
  chars.forEach(c => add((c.slot && c.slot.desk && !c.walking) ? c.slot.y - 1 : c.y, 2, null, c));
  items.sort((a, b) => a.y - b.y);
  items.forEach(i => {
    if (i.kind === 0) { if (!i.s.occ) drawChair(i.s.x, i.s.y); }
    else if (i.kind === 1) { drawDesk(i.s, i.c, t); if (i.c && i.c.drawnSeated) drawHands(i.c, t); }
    else drawChar(i.c, t);
  });
  drawVacantSign('ceo'); drawVacantSign('board');
  // glass wall of the boardroom in front of the table
  R(172, 266, 308, 3, '#9fd8ee66'); R(172, 130, 2, 139, '#9fd8ee88'); R(478, 130, 2, 139, '#9fd8ee88');
  ctx.save(); ctx.globalAlpha = 0.12; ctx.fillStyle = '#9fd8ee'; ctx.fillRect(172, 130, 308, 138);
  ctx.globalAlpha = 0.2; ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.moveTo(190, 268); ctx.lineTo(210, 268); ctx.lineTo(260, 130); ctx.lineTo(240, 130); ctx.fill();
  ctx.beginPath(); ctx.moveTo(280, 268); ctx.lineTo(290, 268); ctx.lineTo(330, 130); ctx.lineTo(320, 130); ctx.fill();
  ctx.restore();
  const nav = navOrder();
  chars.forEach(c => drawOverlay(c, t, nav.indexOf(c.id)));
}

/* ------------------------------------------------------------ header / panel */
const chipText = {};
const hiddenChip = document.createElement('span');
(function () {
  const box = $('counts');
  ROLES.forEach(r => {
    const sp = document.createElement('span'); sp.className = 'chip'; sp.style.marginRight = '10px';
    const d = document.createElement('span'); d.className = 'dot'; d.style.background = ROLE_COL[r];
    chipText[r] = document.createTextNode(r + ' 0');
    sp.appendChild(d); sp.appendChild(chipText[r]); box.appendChild(sp);
  });
  hiddenChip.className = 'chip'; box.appendChild(hiddenChip);
})();
function updateHeader() {
  $('dev').textContent = 'developer: ' + developer;
  const counts = {}; ROLES.forEach(r => counts[r] = 0);
  jobsById.forEach(j => { counts[normRole(j.role)]++; });   // every listed job, with or without a desk character
  let hidden = 0;
  jobsById.forEach((j, id) => { if (!chars.has(id) && !left.has(id)) hidden++; });
  ROLES.forEach(r => { const t = chipText[r]; const v = r + ' ' + counts[r]; if (t.data !== v) t.data = v; });
  const hv = hidden ? '+' + hidden + ' not shown (no free desk)' : '';
  if (hiddenChip.textContent !== hv) hiddenChip.textContent = hv;
  const a = $('age');
  a.textContent = lastOk ? 'updated ' + Math.max(0, Math.floor((Date.now() - lastOk) / 1000)) + 's ago' : 'waiting for data';
  const b = $('banner');
  jobsStale = !!(apiError && lastOk && Date.now() - lastOk > 3 * pollMs);   // the jobs on screen are old, not current
  const mins = Math.floor((Date.now() - lastOk) / 60000);
  const msg = apiError ? 'API error: ' + apiError + (jobsStale ? ' (the jobs shown are from ' + (mins ? mins + ' min' : 'under 1 min') + ' ago)' : '') : '';   // rewriting a role=alert node makes screen readers repeat it
  document.querySelector('main').classList.toggle('stale', jobsStale);
  if (b.textContent !== msg) b.textContent = msg;
  const shown = msg ? 'block' : 'none';
  if (b.style.display !== shown) b.style.display = shown;
  updateTitle(); tickPanel(); updateFilterInfo(); renderTimeline();
}
// The tab title carries the counts, so a background tab shows when something finished or needs a look.
function updateTitle() {
  let running = 0, blocked = 0, failed = 0;
  jobsById.forEach(j => { const k = stateKey(j); if (k === 'running') running++; else if (k === 'blocked') blocked++; else if (k === 'failed') failed++; });
  const parts = [];
  if (running) parts.push(running + ' running'); if (blocked) parts.push(blocked + ' blocked'); if (failed) parts.push(failed + ' failed');
  const title = (jobsStale ? '(stale) ' : '') + (parts.length ? '(' + parts.join(', ') + ') ' : '') + (DEMO ? 'kr office (DEMO data)' : 'kr office');
  if (document.title !== title) document.title = title;
}
// The sessions kr recorded on this machine (the server reads state.json; AWS is not asked). With no job running
// and a session that is probably still up, the hint says it is billed until it ends.
let sessionInfo = null;
let trustedRepos = [];   // owner/repo of the remotes of the repository kr office was started in; [] = unknown
const IDLE_HINT_SECONDS = 300;
function pollSession() {
  let p;
  try { p = api('/api/session'); } catch (e) { return; }
  p.then(d => { sessionInfo = d && Array.isArray(d.sessions) ? d : null; trustedRepos = d && Array.isArray(d.trusted_repos) ? d.trusted_repos.filter(x => typeof x === 'string') : []; updateHint(); }).catch(() => { sessionInfo = null; updateHint(); });
}
function updateHint() {
  const el = $('hint');
  let msg = '';
  const alive = sessionInfo ? sessionInfo.sessions.filter(s => s.probably_alive) : [];
  let active = 0;
  jobsById.forEach(j => { const k = stateKey(j); if (k === 'running' || k === 'blocked') active++; });
  if (alive.length && !active) {
    const idle = Math.min.apply(null, alive.map(s => (s.idle_seconds === null || s.idle_seconds === undefined) ? Infinity : s.idle_seconds));
    if (idle >= IDLE_HINT_SECONDS) {
      msg = alive.length + (alive.length === 1 ? ' session is' : ' sessions are') + ' probably still up with no job running, idle for ' + fmtDur(idle)
        + '. It is billed until it ends. Run: kr stop --all';
    }
  }
  if (el.textContent !== msg) el.textContent = msg;
  if (el.hidden !== !msg) el.hidden = !msg;
  updateHealth();
}
// Health card: recorded sessions that are probably up (age, idle time, time left) and running jobs whose heartbeat is
// late. Only /api/session and the loaded jobs are used; nothing is asked of AWS. Jobs are not matched to sessions.
const SESSION_MAX_SECONDS = 8 * 3600, LATE_BEAT_SECONDS = 75, NEAR_END_SECONDS = 3600;
function healthLines() {
  const lines = [];
  const alive = sessionInfo ? sessionInfo.sessions.filter(s => s.probably_alive) : [];
  alive.forEach(s => {
    const age = typeof s.age_seconds === 'number' ? s.age_seconds : null, idle = typeof s.idle_seconds === 'number' ? s.idle_seconds : null;
    let t = 'session ' + String(s.id).slice(0, 12) + ': up ' + (age === null ? '?' : fmtDur(age)) + ', idle ' + (idle === null ? '?' : fmtDur(idle));
    if (age !== null && age >= SESSION_MAX_SECONDS - NEAR_END_SECONDS) t += ' (ends at 8 h)';
    lines.push(t);
  });
  let active = 0, late = 0;
  jobsById.forEach(j => {
    if (j.state === 'finished' || j.state === 'stale') return;
    active++; if (typeof j.beat_age === 'number' && j.beat_age > LATE_BEAT_SECONDS) late++;
  });
  if (alive.length) lines.push(active + (active === 1 ? ' job' : ' jobs') + ' running (not matched to sessions)');
  if (late) lines.push(late + (late === 1 ? ' running job has' : ' running jobs have') + ' a heartbeat older than ' + LATE_BEAT_SECONDS + ' s; it may stop soon');
  return lines;
}
function updateHealth() {
  const el = $('health'); if (!el) return;
  const msg = healthLines().join('. ');
  if (el.textContent !== msg) el.textContent = msg;
  if (el.hidden !== !msg) el.hidden = !msg;
}
let jobsBusy = false, polledAt = 0, lastPollAt = 0, pollTimer = 0, pollMs = JOBS_POLL_MS, jobsEtag = '', jobsEtagFor = null, forceFresh = false;
const HIDDEN_POLL_MS = 30000;   // a hidden tab polls this slowly, and only while notifications are on
function nextPollMs() {   // 5 s while a job runs or is blocked, 20 s when nothing can change by itself
  for (const j of jobsById.values()) { const k = stateKey(j); if (k === 'running' || k === 'blocked') return JOBS_POLL_MS; }
  return jobsById.size ? IDLE_POLL_MS : JOBS_POLL_MS;   // no jobs yet: the first one should show quickly
}
function pollJobs() {
  clearTimeout(pollTimer);
  if (document.hidden && !(notifyOn && Date.now() - lastPollAt >= HIDDEN_POLL_MS)) { pollTimer = setTimeout(pollJobs, JOBS_POLL_MS); return; }   // no S3 reads for a background tab
  if (jobsBusy) return;   // a slow reply must not be overtaken by a newer one; its end schedules the next poll
  jobsBusy = true; lastPollAt = Date.now();
  let p;
  const query = [jobLimit ? 'limit=' + jobLimit : '', forceFresh ? 'refresh=1' : ''].filter(Boolean).join('&');
  forceFresh = false;
  const tag = jobsEtagFor === jobLimit ? jobsEtag : '';   // an old server sends no ETag: then every reply is whole
  try { p = api('/api/jobs' + (query ? '?' + query : ''), tag); } catch (e) { p = Promise.reject(e); }
  const askedFor = jobLimit;
  p.then(d => {
    if (d === null) { lastOk = Date.now(); apiError = null; jobsStale = false; return; }   // 304: the list did not change
    jobsEtag = lastEtag; jobsEtagFor = askedFor;
    developer = String(d.developer || '-'); lastOk = Date.now(); apiError = null;
    jobTotal = Number(d.total) || 0; jobsStale = false;
    polledAt = Number(d.generated_at) || Date.now() / 1000;
    const list = Array.isArray(d.jobs) ? d.jobs : [];
    notifyChanges(list);
    sync(list);
    refreshFilterOptions();
    renderBoards();
    renderBatchStrip(); renderStats(); renderTimeline(); pollSession();
    if (pendingJob) { const want = pendingJob; pendingJob = null; if (jobsById.has(want)) select(want); else writeHash(); }   // a job named in the address
    if (selected && !jobsById.has(selected)) closePanel();   // the job left the list; stop polling its log
    else if (selected) fillPanel();
  }).catch(e => { apiError = String(e && e.message || e); }).then(() => {
    jobsBusy = false; pollMs = nextPollMs(); pollTimer = setTimeout(pollJobs, pollMs); updateHeader();
  });
}

const term = $('term'); let logNode = null, logLen = 0, logOff = -1, logTimer = 0, logBusy = null, logFor = null, stick = true, logGen = 0, logIdle = 0, logIdleGen = -1;
term.addEventListener('scroll', () => { stick = term.scrollTop + term.clientHeight >= term.scrollHeight - 8; });
function shortOf(job) { return /^[0-9a-f]{4}$/.test(job.short) ? job.short : job.id; }
function row(dl, k, v) { const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; dl.appendChild(dt); dl.appendChild(dd); return dd; }
let elapsedDd = null, beatDd = null;
function elapsedText(j, late) {
  if (j.elapsed === null || j.elapsed === undefined) return '-';
  if (j.state === 'finished') return (j.elapsed_approx ? '~' : '') + fmtDur(j.elapsed);
  if (j.state === 'stale') return '~' + fmtDur(j.elapsed);   // stopped at the last heartbeat: the clock does not run on
  return fmtDur(j.elapsed + late);
}
function beatText(j, late) { return j.beat_age === null || j.beat_age === undefined ? 'none yet' : fmtDur(j.beat_age + late) + ' ago'; }
function tickPanel() {   // the two clocks in the panel run on between polls
  const j = selected && jobsById.get(selected); if (!j) return;
  const late = Math.min(Math.max(0, Date.now() / 1000 - polledAt), 120);
  if (elapsedDd) elapsedDd.textContent = elapsedText(j, late);
  if (beatDd) beatDd.textContent = beatText(j, late);
}
function diffText(d) {   // what the job committed, from result.json
  if (!d || !(d.commits || d.files)) return '';
  return d.files + (d.files === 1 ? ' file' : ' files') + ', +' + d.added + ' -' + d.deleted + ', ' + d.commits + (d.commits === 1 ? ' commit' : ' commits');
}
function testsText(t) { return t ? t.passed + ' passed' + (t.failed ? ', ' + t.failed + ' failed' : '') : ''; }
function resultText(r) {
  if (!r || !r.status || r.status === 'skipped') return '';
  if (r.status === 'clean') return 'nothing unsaved';
  if (r.status === 'preserved') return 'saved to ' + (r.branch || 'a safety branch');
  return 'could not be saved' + (r.reason ? ': ' + r.reason : '');
}
function fillPanel() {
  const j = jobsById.get(selected); if (!j) return;
  const role = normRole(j.role);
  $('pTitle').textContent = role + ' ' + shortOf(j);
  $('pSummary').textContent = j.prompt || j.summary || '';
  const dl = $('pInfo'); dl.textContent = '';
  row(dl, 'role', role + (j.role_source === 'inferred' ? ' (inferred from the ' + (j.mode === 'exec' ? 'command' : 'prompt') + ')' : ''));
  row(dl, 'mode', String(j.mode)); row(dl, 'repo', j.repo || '-');
  row(dl, 'state', String(j.state) + ' (' + String(j.activity) + ')' + (j.state === 'stale' ? ': no heartbeat lately, the job has probably stopped (its session may have ended)' : ''));
  row(dl, 'exit code', j.exit_code === null || j.exit_code === undefined ? '-' : String(j.exit_code) + (exitLong(j.exit_code) ? ' (' + exitLong(j.exit_code) + ')' : ''));
  row(dl, 'started', String(j.started_at || '-'));
  elapsedDd = row(dl, j.state === 'finished' ? 'ran for' : (j.state === 'stale' ? 'ran until last heartbeat' : 'running for'), '');
  beatDd = j.state === 'finished' ? null : row(dl, 'heartbeat', '');
  if (j.batch) row(dl, 'batch', String(j.batch));
  if (j.error) row(dl, 'error', String(j.error));
  if (j.branch) row(dl, 'branch', String(j.branch) + (j.branch_source === 'result' ? ' (from result.json)' : ''));
  const saved = resultText(j.result); if (saved) row(dl, 'saved work', saved);
  const changes = diffText(j.result && j.result.diff);
  if (changes) row(dl, 'changes', changes);
  if (j.result && j.result.diff && j.result.diff.subject) row(dl, 'last commit', String(j.result.diff.subject));
  const tests = testsText(j.tests); if (tests) row(dl, 'tests', tests + ' (last summary in the log)');
  if (j.model) row(dl, 'model', String(j.model));
  if (j.base) row(dl, 'base branch', String(j.base));
  if (j.resume_of) parentRow(dl, String(j.resume_of));
  const cnt = j.result && j.result.counts, scope = cnt ? ' (whole log)' : (j.state === 'finished' ? ' (last 16 KB of the log only: this job has no whole-log count)' : ' (last 16 KB of the log so far)');
  row(dl, 'tools', String(j.tools) + scope);
  row(dl, 'sub-agents', String(j.subagents) + (j.subagent_names && j.subagent_names.length ? ': ' + j.subagent_names.join('; ') : '') + scope);
  row(dl, 'blocked', String(j.blocked) + (j.blocked_last ? ': ' + j.blocked_last : '') + scope);
  if (cnt && cnt.guard) cnt.guard.forEach(g => row(dl, 'guard block x' + g.count, g.msg + (g.hint ? ' (hint: ' + g.hint + ')' : '')));
  if (cnt && cnt.truncated) row(dl, 'counts', 'at least these numbers: only the first 64 MB of the log was counted');
  if (j.state === 'finished' && exitNext(j.exit_code)) row(dl, 'what to do', exitNext(j.exit_code));
  if (j.state === 'finished' && j.exit_code !== 0 && j.result && j.result.reason) row(dl, 'reason', String(j.result.reason));
  if (j.error_line) row(dl, 'last error', String(j.error_line));
  tickPanel();
  $('bAttach').textContent = 'copy: kr attach --job ' + shortOf(j);
  $('bLogs').textContent = 'copy: kr logs ' + shortOf(j);
  $('bCancel').textContent = 'copy: kr cancel ' + shortOf(j); $('bCancel').hidden = j.state === 'finished';
  $('bResume').textContent = 'copy: kr resume ' + shortOf(j); $('bResume').hidden = j.mode === 'exec';
}
function parentRow(dl, pid) {   // the job this one continues: a button that opens it when it is in the loaded list
  const dd = row(dl, 'continues job', '');
  const parent = jobsById.get(pid);
  if (!parent) { dd.textContent = pid + ' (not in the loaded list)'; return; }
  const b = document.createElement('button'); b.type = 'button'; b.textContent = pid; b.title = 'Open the job this one continues';
  b.addEventListener('click', () => select(pid));
  dd.appendChild(b);
  const bits = [parent.state, parent.repo, parent.branch].filter(x => x && typeof x === 'string');
  if (bits.length) dd.appendChild(document.createTextNode(' (' + bits.join(', ') + ')'));
}
let opener = null;   // what had focus before the panel opened: a DOM node, or a data-focus-key
function select(id) {
  if (!jobsById.has(id)) return;
  const wasOpen = $('panel').classList.contains('open');
  const ae = document.activeElement;
  if (!wasOpen && ae && !$('panel').contains(ae)) opener = ae.dataset && ae.dataset.focusKey ? ae.dataset.focusKey : ae;
  selected = id; $('panel').classList.add('open');
  fillPanel(); renderBoards(); layout(); renderTimeline(); writeHash();
  if (!wasOpen || logFor !== id) $('pTitle').focus({ preventScroll: true });
  if (logFor !== id) {
    logFor = id; logOff = -1; resetLog(); stick = true; logGen++; setPaused(false);
    clearTimeout(logTimer); pollLog(logGen);
  }
}
function closePanel() {
  if (pendingJob && !selected) { pendingJob = null; writeHash(); }
  if (!selected && !logFor) return;
  const panel = $('panel'), inside = panel.contains(document.activeElement);
  selected = null; pendingJob = null; logFor = null; logGen++; clearTimeout(logTimer); panel.classList.remove('open'); renderBoards(); layout(); renderTimeline(); writeHash();
  if (inside) {   // focus must not fall back to <body>
    let back = typeof opener === 'string' ? Array.from(document.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === opener) : opener;
    if (!back || !back.isConnected) back = cv;
    back.focus({ preventScroll: true });
  }
  opener = null;
}
// The raw log text is kept (up to 400000 characters) so the view can be filtered, paused and copied.
let logRaw = '', logPaused = false, logToolsOnly = false;
const TOOL_LINE = /^\[tool\]|kr-guard BLOCKED|^kr: /;
let logQuery = '', logMarks = [], logCur = -1;   // the log search: the text to find, its <mark> nodes and the current one
function resetLog() { logMarks = []; logCur = -1; $('lSearchInfo').textContent = ''; term.textContent = ''; logNode = document.createTextNode(''); term.appendChild(logNode); logLen = 0; logRaw = ''; }
function logView() { return logToolsOnly ? logRaw.split('\n').filter(l => TOOL_LINE.test(l)).join('\n') : logRaw; }
let logJump = false;   // the next showLog scrolls to the current search hit
function showLog() {   // draw the whole kept log again (after unpausing or changing the filter)
  if (!logNode) resetLog();
  const view = logView();
  if (logQuery) { renderMarked(view, logJump); logJump = false; return; }
  if (logNode.parentNode !== term) { term.textContent = ''; term.appendChild(logNode); logMarks = []; logCur = -1; }
  logNode.data = view; logLen = view.length;
  if (stick) term.scrollTop = term.scrollHeight;
}
function appendLog(text) {   // one text node and a running length: no textContent read per poll
  if (!logNode) resetLog();
  logRaw += text;
  if (logRaw.length > 400000) logRaw = logRaw.slice(-300000);
  if (logPaused) return;   // the text is kept; unpausing shows it
  if (logToolsOnly || logQuery) { showLog(); return; }
  logNode.appendData(text); logLen += text.length;
  if (logLen > 400000) { logNode.deleteData(0, logLen - 300000); logLen = 300000; }
}
/* Log search: a plain, case-insensitive substring over the log text the page holds (the newest part of a long log),
   drawn as text nodes and <mark> elements, at most MAX_MARKS of them. No HTML is built from the log. */
const MAX_MARKS = 1000;
function renderMarked(view, jump) {
  const hay = view.toLowerCase().length === view.length ? view.toLowerCase() : view, q = hay === view ? logQuery : logQuery.toLowerCase();
  const frag = document.createDocumentFragment(), keep = logCur;
  logMarks = [];
  let at = 0, i;
  while (logMarks.length < MAX_MARKS && (i = hay.indexOf(q, at)) >= 0) {
    if (i > at) frag.appendChild(document.createTextNode(view.slice(at, i)));
    const m = document.createElement('mark'); m.textContent = view.slice(i, i + q.length); frag.appendChild(m); logMarks.push(m);
    at = i + q.length;
  }
  frag.appendChild(document.createTextNode(view.slice(at)));
  term.textContent = ''; term.appendChild(frag); logLen = view.length;
  logCur = logMarks.length ? Math.min(Math.max(keep, 0), logMarks.length - 1) : -1;
  markCurrent(!!jump);
  if (stick && !jump) term.scrollTop = term.scrollHeight;
}
function markCurrent(scroll) {
  logMarks.forEach((m, k) => m.classList.toggle('cur', k === logCur));
  const info = !logQuery ? '' : (logMarks.length ? (logCur + 1) + ' of ' + logMarks.length + (logMarks.length >= MAX_MARKS ? '+' : '') : 'no match');
  if ($('lSearchInfo').textContent !== info) $('lSearchInfo').textContent = info;
  if (scroll && logCur >= 0) {
    const m = logMarks[logCur].getBoundingClientRect(), t = term.getBoundingClientRect();
    term.scrollTop += m.top - t.top - term.clientHeight / 2; stick = false;
  }
}
function setLogQuery(q) {
  logQuery = q; logCur = -1;
  if (!logNode) resetLog();
  if (!logPaused || !q) { logJump = true; showLog(); } else markCurrent(false);
  if (!q) markCurrent(false);
  if (q && logMarks.length) { logCur = logMarks.length - 1; markCurrent(true); }   // start at the newest hit
}
function stepLogSearch(d) {
  if (!logMarks.length) return;
  logCur = (logCur + d + logMarks.length) % logMarks.length; markCurrent(true);
}
let searchTimer = 0;
$('lSearch').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => setLogQuery($('lSearch').value), 150); });
$('lSearch').addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); clearTimeout(searchTimer); if ($('lSearch').value !== logQuery) setLogQuery($('lSearch').value); else stepLogSearch(ev.shiftKey ? -1 : 1); } });
$('lNext').addEventListener('click', () => stepLogSearch(1));
$('lPrev').addEventListener('click', () => stepLogSearch(-1));
function setPaused(on) {
  logPaused = on;
  const b = $('lPause'); b.textContent = on ? 'resume' : 'pause'; b.setAttribute('aria-pressed', on ? 'true' : 'false');
  if (!on && logNode) showLog();
}
$('lPause').addEventListener('click', () => setPaused(!logPaused));
$('lTools').addEventListener('click', () => {
  logToolsOnly = !logToolsOnly; $('lTools').setAttribute('aria-pressed', logToolsOnly ? 'true' : 'false');
  if (!logPaused) showLog();
});
$('lWrap').addEventListener('click', () => {
  const wrap = term.classList.toggle('nowrap') === false; $('lWrap').setAttribute('aria-pressed', wrap ? 'true' : 'false');
});
$('lCopy').addEventListener('click', () => { if (logRaw) copy(logRaw, 'the log (' + logRaw.length + ' characters)'); });
function pollLog(gen) {
  if (gen !== logGen || !logFor) return;
  if (logBusy === gen) return;   // a request for this log is still in flight; its reply schedules the next poll
  if (document.hidden) { logTimer = setTimeout(() => pollLog(gen), 2000); return; }
  logBusy = gen;
  let p;
  try { p = api('/api/jobs/' + encodeURIComponent(logFor) + '/log?offset=' + logOff); } catch (e) { p = Promise.reject(e); }
  p.then(d => {
    if (logBusy === gen) logBusy = null;
    if (gen !== logGen) return;
    if (d.text) {
      appendLog(String(d.text));
      if (stick) term.scrollTop = term.scrollHeight;
    }
    if (typeof d.offset === 'number') logOff = d.offset;
    $('termInfo').textContent = d.done ? 'log complete' : (d.live ? 'live copy of the log, updated about once a minute' : 'live, refreshing every 2 s')
      + (logPaused ? ' (paused)' : '');
    if (logIdleGen !== gen) { logIdleGen = gen; logIdle = 0; }
    const sj = jobsById.get(logFor);
    logIdle = d.text || !sj || sj.state !== 'stale' ? 0 : Math.min(logIdle + 1, 3);   // a stale job's quiet log: 2 s, 4 s, 8 s, then 15 s
    if (!d.done) logTimer = setTimeout(() => pollLog(gen), logIdle ? Math.min(15000, 2000 * 2 ** logIdle) : 2000);
  }).catch(e => {
    if (logBusy === gen) logBusy = null;
    if (gen !== logGen) return;
    $('termInfo').textContent = 'log error: ' + String(e && e.message || e);
    logTimer = setTimeout(() => pollLog(gen), 4000);
  });
}
function copy(text, label) {
  const done = () => { $('copyInfo').textContent = 'copied: ' + (label || text); };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
  else fallbackCopy(text, done);
}
function fallbackCopy(text, done) {
  const ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
  if (ok) done(); else $('copyInfo').textContent = 'copy failed';
  document.body.removeChild(ta);
}
function summaryText(j) {   // Markdown for a PR or a chat: the 120 character summary only, never the full prompt
  const role = normRole(j.role), k = stateKey(j), lines = [];
  lines.push('**' + role + ' ' + shortOf(j) + '**: ' + String(j.summary || '').slice(0, 120));
  lines.push('- state: ' + k + (j.exit_code === null || j.exit_code === undefined ? '' : ', exit code ' + j.exit_code + (exitLong(j.exit_code) ? ' (' + exitLong(j.exit_code) + ')' : '')));
  lines.push('- ' + (j.state === 'finished' ? 'ran for: ' : 'running for: ') + elapsedText(j, 0));
  if (j.repo) lines.push('- repo: ' + j.repo);
  if (j.branch) lines.push('- branch: ' + j.branch);
  const links = j.links && typeof j.links === 'object' ? j.links : {};
  const link = safeGithubUrl(links.pr) || safeGithubUrl(links.compare);
  if (link) lines.push('- ' + (safeGithubUrl(links.pr) ? 'pull request: ' : 'compare: ') + link);
  const size = diffText(j.result && j.result.diff); if (size) lines.push('- changes: ' + size);
  const tests = testsText(j.tests); if (tests) lines.push('- tests: ' + tests);
  if (j.blocked) lines.push('- guard blocks: ' + j.blocked);
  if (j.error_line) lines.push('- last error: ' + String(j.error_line).slice(0, 200));
  return lines.join('\n');
}
$('bSummary').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy(summaryText(j), 'the summary of ' + shortOf(j)); });
$('bAttach').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('kr attach --job ' + shortOf(j)); });
$('bLogs').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('kr logs ' + shortOf(j)); });
$('bCancel').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('kr cancel ' + shortOf(j)); });
$('bResume').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('kr resume ' + shortOf(j) + ' \"what to do next\"'); });
$('pClose').addEventListener('click', closePanel);

/* ------------------------------------------------------------ boards (DOM, textContent only) */
const COLS = [
  { key: 'prog', title: 'In progress', cls: 'c-prog' }, { key: 'block', title: 'Blocked', cls: 'c-block' },
  { key: 'done', title: 'Done', cls: 'c-done' }, { key: 'fail', title: 'Failed', cls: 'c-fail' },
];
const NOTE_BG = { ceo: '#c0392b', board: '#7a55ad', dev: '#2a6fc0', qa: '#3cb371', research: '#d9a441', ops: '#e67e22' };   // note colours keep 4.5:1 with NOTE_TEXT
const NOTE_TEXT = { ceo: '#fff', board: '#fff', dev: '#fff', qa: '#10241a', research: '#2a1c04', ops: '#2a1604' };
function bucket(j) {
  if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'fail';
  return j.activity === 'blocked' ? 'block' : 'prog';
}
const colBoxes = {};
(function () {
  const box = $('cols');
  COLS.forEach(c => {
    const col = document.createElement('div'); col.className = 'col ' + c.cls;
    const h = document.createElement('h3'); const t = document.createElement('span'); t.textContent = c.title;
    const n = document.createElement('span'); h.appendChild(t); h.appendChild(n);
    const cards = document.createElement('div'); cards.className = 'cards'; cards.setAttribute('role', 'list'); cards.setAttribute('aria-label', c.title + ' jobs');
    col.appendChild(h); col.appendChild(cards); box.appendChild(col);
    colBoxes[c.key] = { cards, n };
  });
})();
function linkRepo(u) {   // lower-case owner/repo of a github.com URL, or ''
  const m = /^https:\/\/github\.com\/([^/]+\/[^/]+)/.exec(u || '');
  return m ? m[1].toLowerCase() : '';
}
function safeGithubUrl(u) {
  if (typeof u !== 'string' || u.length > 300) return null;
  let p;
  try { p = new URL(u); } catch (e) { return null; }
  if (p.protocol !== 'https:' || p.hostname !== 'github.com') return null;
  return p.href;
}
function pinState(j) {
  const b = bucket(j);
  if (b === 'done') return ['done', 's-done'];
  if (b === 'fail') return ['failed' + (j.exit_code === null || j.exit_code === undefined ? '' : ' (' + j.exit_code + (exitShort(j.exit_code) ? ' ' + exitShort(j.exit_code) : '') + ')'), 's-fail'];
  if (b === 'block') return ['blocked', 's-block'];
  return [j.state === 'stale' ? 'stale' : 'running', 's-prog'];
}
/* ------------------------------------------------------------ filters */
const filters = { role: '', state: '', repo: '', batch: '', text: '' };
const NO_BATCH = '(no batch)';
const FILTER_STATES = ['running', 'blocked', 'done', 'failed', 'stale'];
function filterActive() { return !!(filters.role || filters.state || filters.repo || filters.batch || filters.text); }
function jobMatches(j) {
  if (filters.role && normRole(j.role) !== filters.role) return false;
  if (filters.state && stateKey(j) !== filters.state) return false;
  if (filters.repo && (j.repo || '') !== filters.repo) return false;
  if (filters.batch && (filters.batch === NO_BATCH ? !!j.batch : j.batch !== filters.batch)) return false;
  if (filters.text && !(String(j.id) + ' ' + String(j.summary || '') + ' ' + String(j.branch || '')).toLowerCase().includes(filters.text.toLowerCase())) return false;
  return true;
}
const filterKeys = {};
function fillSelect(sel, label, values, current) {   // rebuilt only when the list of values changes, so an open dropdown is left alone
  const all = values.slice(); if (current && all.indexOf(current) < 0) all.push(current);
  const key = all.join('\n');
  if (filterKeys[sel.id] === key) return;
  filterKeys[sel.id] = key;
  sel.textContent = '';
  const first = document.createElement('option'); first.value = ''; first.textContent = 'any ' + label; sel.appendChild(first);
  all.forEach(v => { const o = document.createElement('option'); o.value = v; o.textContent = v; sel.appendChild(o); });
  sel.value = current;
}
function refreshFilterOptions() {
  const repos = new Set(), batches = new Set();
  let unbatched = false;
  jobsById.forEach(j => { if (j.repo) repos.add(j.repo); if (j.batch) batches.add(String(j.batch)); else unbatched = true; });
  fillSelect($('fRole'), 'role', ROLES, filters.role);
  fillSelect($('fState'), 'state', FILTER_STATES, filters.state);
  fillSelect($('fRepo'), 'repo', Array.from(repos).sort(), filters.repo);
  fillSelect($('fBatch'), 'batch', Array.from(batches).sort().concat(batches.size && unbatched ? [NO_BATCH] : []), filters.batch);
}
function updateFilterInfo() {
  let n = 0; jobsById.forEach(j => { if (jobMatches(j)) n++; });
  const msg = filterActive() ? n + ' of ' + jobsById.size + ' jobs match' : '';
  const el = $('fInfo'); if (el.textContent !== msg && !notifyMsg) el.textContent = msg;
  $('bClear').hidden = !filterActive();
  const nothing = !!lastOk && !jobsById.size, em = $('emptyMsg');
  if (em.hidden === nothing) em.hidden = !nothing;
  if (nothing) { const t = 'No jobs for developer ' + developer + ' yet. Start one with kr run.'; if (em.textContent !== t) em.textContent = t; }
  const cnt = jobsById.size + ' of ' + jobTotal + ' jobs';   // the server lists the newest ones only
  const more = jobTotal > jobsById.size && (jobLimit || jobsById.size) < JOBS_LIMIT_MAX;
  const jc = $('jobCount'); const ct = lastOk && jobTotal > jobsById.size ? 'showing ' + cnt : '';
  if (jc.textContent !== ct) jc.textContent = ct;
  if ($('bMore').hidden === more) $('bMore').hidden = !more;
}
$('bMore').addEventListener('click', () => {   // asks the server for more, 30 at a time, at most JOBS_LIMIT_MAX (every job costs several S3 reads a poll)
  jobLimit = Math.min(JOBS_LIMIT_MAX, Math.max(jobLimit, jobsById.size) + 30);
  $('bMore').hidden = true; pollJobs();
});
function applyFilters() { renderBoards(); updateFilterInfo(); renderBatchStrip(); renderTimeline(); writeHash(); }
function clearFilters() {
  filters.role = filters.state = filters.repo = filters.batch = filters.text = '';
  $('fText').value = ''; refreshFilterOptions();
  ['fRole', 'fState', 'fRepo', 'fBatch'].forEach(id => { $(id).value = ''; });
  applyFilters();
}
$('bClear').addEventListener('click', clearFilters);
/* The address hash keeps the filters, the view and the open job: #role=dev&state=failed&q=text&view=timeline&job=ID.
   Values are checked when read (a list, a pattern or a length), only ever shown with textContent, and the token is never written. */
const HASH_JOB = /^j\d{8}-\d{6}-[0-9a-f]{4,6}$/;
let pendingJob = null;   // a job from the address, opened after the first poll when it is listed
function readHash() {
  const h = new URLSearchParams(location.hash.replace(/^#/, ''));
  const pick = (k, list) => { const v = h.get(k) || ''; return list.indexOf(v) >= 0 ? v : ''; };
  const text = (k) => { const v = h.get(k) || ''; return v.length <= 200 && !/[\u0000-\u001f]/.test(v) ? v : ''; };
  filters.role = pick('role', ROLES); filters.state = pick('state', FILTER_STATES);
  filters.repo = text('repo'); filters.batch = text('batch'); filters.text = text('q').trim();
  $('fText').value = filters.text;
  if (HASH_JOB.test(h.get('job') || '')) pendingJob = h.get('job');
  return h.get('view') === 'timeline';
}
function writeHash() {
  const h = new URLSearchParams();
  if (filters.role) h.set('role', filters.role);
  if (filters.state) h.set('state', filters.state);
  if (filters.repo) h.set('repo', filters.repo);
  if (filters.batch) h.set('batch', filters.batch);
  if (filters.text) h.set('q', filters.text);
  if (timelineOn) h.set('view', 'timeline');
  if (selected || pendingJob) h.set('job', selected || pendingJob);
  const s = h.toString();
  if (location.hash.replace(/^#/, '') !== s) history.replaceState(null, '', location.pathname + location.search + (s ? '#' + s : ''));   // replace: Back still leaves the page
}
[['fRole', 'role'], ['fState', 'state'], ['fRepo', 'repo'], ['fBatch', 'batch']].forEach(([id, key]) => {
  $(id).addEventListener('change', () => { filters[key] = $(id).value; applyFilters(); });
});
$('fText').addEventListener('input', () => { filters.text = $('fText').value.trim(); applyFilters(); });

/* ------------------------------------------------------------ batches: one chip per kr fan or kr flow, with progress */
let batchKey = '';
const BATCH_REUSE_SECONDS = 8 * 3600;   // a kr fan or kr flow run cannot last longer than a session
function idSpanSeconds(a, b) {   // job ids start with a UTC timestamp (YYYYMMDD-HHMMSS)
  const t = id => { const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(id); return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) / 1000 : null; };
  const x = t(a), y = t(b); return x === null || y === null ? 0 : Math.abs(y - x);
}
function renderBatchStrip() {
  const groups = new Map();
  jobsById.forEach(j => {
    if (!j.batch) return;
    const g = groups.get(j.batch) || { n: 0, done: 0, failed: 0, latest: '', first: '', blocked: 0, tailOnly: 0 };
    if (!g.first || j.id < g.first) g.first = j.id;
    g.blocked += j.blocked | 0; if (!(j.result && j.result.counts)) g.tailOnly++;
    g.n++; if (j.id > g.latest) g.latest = j.id;
    const k = stateKey(j); if (k === 'done') g.done++; else if (k === 'failed') g.failed++;
    groups.set(j.batch, g);
  });
  const list = Array.from(groups.entries()).sort((a, b) => (a[1].latest < b[1].latest ? 1 : -1)).slice(0, 6);
  const key = JSON.stringify([list, filters.batch]);
  if (key === batchKey) return;
  batchKey = key;
  const box = $('batches'); box.textContent = '';
  list.forEach(([name, g]) => {
    const b = document.createElement('button'); b.type = 'button';
    b.className = 'bchip' + (g.failed ? ' bad' : '');
    b.style.setProperty('--p', Math.round(100 * g.done / g.n) + '%');
    const more = jobTotal > jobsById.size;   // older jobs are not loaded, so the batch may be bigger than it looks
    const reused = idSpanSeconds(g.first, g.latest) > BATCH_REUSE_SECONDS;
    b.textContent = name + ': ' + g.done + ' of ' + (more ? 'at least ' : '') + g.n + ' done' + (g.failed ? ', ' + g.failed + ' failed' : '') + (g.blocked ? ', ' + g.blocked + ' guard blocks' + (g.tailOnly ? ' (' + g.tailOnly + ' of ' + g.n + ' jobs counted from the log tail only)' : '') : '') + (reused ? ' (label reused?)' : '');
    b.setAttribute('aria-pressed', filters.batch === name ? 'true' : 'false');
    b.title = 'Show only the jobs of ' + name + (more ? '. Counts cover the loaded jobs only; older ones may belong to it.' : '')
      + (reused ? '. Its jobs started more than 8 hours apart, so two runs probably share this label.' : '');
    b.addEventListener('click', () => {
      filters.batch = filters.batch === name ? '' : name;
      refreshFilterOptions(); $('fBatch').value = filters.batch; applyFilters();
    });
    box.appendChild(b);
  });
}

/* ------------------------------------------------------------ statistics: outcome and duration of the listed jobs */
function median(a) { const s = a.slice().sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; }
function renderStats() {
  const box = $('stats'); if (!box) return;
  const byRole = new Map(); let n = 0;
  jobsById.forEach(j => {
    if (j.state !== 'finished') return;
    n++;
    const r = normRole(j.role), g = byRole.get(r) || { n: 0, ok: 0, times: [], approx: 0 };
    g.n++; if (j.exit_code === 0) g.ok++;
    if (j.elapsed !== null && j.elapsed !== undefined) { if (j.elapsed_approx) g.approx++; else g.times.push(j.elapsed); }
    byRole.set(r, g);
  });
  if (!n) { box.textContent = ''; return; }
  const parts = [];
  Array.from(byRole.keys()).sort().forEach(r => {
    const g = byRole.get(r);
    parts.push(r + ' ' + g.ok + '/' + g.n + ' ok' + (g.times.length ? ', median ' + fmtDur(median(g.times)) + ', longest ' + fmtDur(Math.max.apply(null, g.times)) : '') + (g.approx ? ' (' + g.approx + ' not timed exactly)' : ''));
  });
  box.textContent = 'finished jobs among the last ' + jobsById.size + ' listed: ' + parts.join(' | ');
}

/* ------------------------------------------------------------ timeline: one bar per job from its start to its end */
let timelineOn = false, tlKey = '';
const tlRows = new Map();
const tlAxis = [];
function jobStartMs(j) { const s = Date.parse(j.started_at); return isFinite(s) ? s : null; }
function renderTimeline() {
  if (!timelineOn) return;
  const box = $('timeline');
  const now = Date.now();
  const matching = Array.from(jobsById.values()).filter(jobMatches);
  const jobs = matching.filter(j => jobStartMs(j) !== null).sort((a, b) => (a.id < b.id ? -1 : 1));
  const noStart = matching.length - jobs.length, byFilter = jobsById.size - matching.length;
  const hiddenNote = [byFilter ? byFilter + ' hidden by the filters' : '', noStart ? noStart + ' without a start time' : ''].filter(Boolean).join(', ');
  const late = Math.min(Math.max(0, now / 1000 - polledAt), 120);
  const span = j => {   // [start, end] in ms: a running job ends now, a finished one after the time it ran
    const s = jobStartMs(j);
    if (j.state === 'finished') return [s, s + (j.elapsed === null || j.elapsed === undefined ? 0 : j.elapsed * 1000)];
    if (j.state === 'stale' && j.elapsed !== null && j.elapsed !== undefined) return [s, s + j.elapsed * 1000];   // ends at its last heartbeat
    return [s, Math.max(s, j.elapsed === null || j.elapsed === undefined ? now : s + (j.elapsed + late) * 1000)];
  };
  const key = jobs.map(j => j.id).join(',') + '|' + hiddenNote + '|' + jobsById.size;
  if (key !== tlKey) {   // the rows are rebuilt only when the set of jobs changes, so focus and hover survive the clock
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
    tlKey = key; tlRows.clear(); tlAxis.length = 0; box.textContent = '';
    if (!jobs.length) { const e = document.createElement('div'); e.className = 'tl-empty'; e.textContent = !jobsById.size ? (lastOk ? 'No jobs yet. Start one with kr run.' : 'waiting for data') : (filterActive() && !matching.length ? 'no job matches the filters' : 'no job has a start time yet') + (hiddenNote ? ' (' + hiddenNote + ')' : ''); box.appendChild(e); return; }
    const axis = document.createElement('div'); axis.className = 'tl-axis';
    for (let i = 0; i < 5; i++) { const t = document.createElement('span'); axis.appendChild(t); tlAxis.push(t); }
    box.appendChild(axis);
    if (hiddenNote) { const n = document.createElement('div'); n.className = 'tl-note'; n.textContent = 'Not shown: ' + hiddenNote + '.'; box.appendChild(n); }
    jobs.forEach(j => {
      const row = document.createElement('button'); row.type = 'button'; row.className = 'tl-row';
      row.dataset.focusKey = 'tl:' + j.id;
      const lab = document.createElement('span'); lab.className = 'tl-lab'; lab.textContent = normRole(j.role) + ' ' + shortOf(j) + ' ' + String(j.summary || '').slice(0, 40);
      const track = document.createElement('span'); track.className = 'tl-track';
      const bar = document.createElement('span'); track.appendChild(bar);
      row.appendChild(lab); row.appendChild(track);
      row.addEventListener('click', () => select(j.id));
      box.appendChild(row);
      tlRows.set(j.id, { row, bar, lab });
    });
    if (focused) { const again = Array.from(box.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === focused); if (again) again.focus({ preventScroll: true }); }
  }
  if (!jobs.length) return;
  let lo = Infinity, hi = -Infinity;   // the window ends with the last bar (a running job's bar ends about now)
  const spans = new Map();
  jobs.forEach(j => { const s = span(j); spans.set(j.id, s); lo = Math.min(lo, s[0]); hi = Math.max(hi, s[1]); });
  const total = Math.max(hi - lo, 1000);
  tlAxis.forEach((t, i) => {
    const at = lo + total * i / 4;
    t.style.left = (100 * i / 4) + '%';
    const txt = new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: total < 600000 ? '2-digit' : undefined });
    if (t.textContent !== txt) t.textContent = txt;
  });
  jobs.forEach(j => {
    const r = tlRows.get(j.id), s = spans.get(j.id); if (!r) return;
    r.row.classList.toggle('sel', selected === j.id); r.row.setAttribute('aria-pressed', selected === j.id ? 'true' : 'false');
    r.bar.className = 'tl-bar k-' + stateKey(j);
    r.bar.style.left = (100 * (s[0] - lo) / total) + '%';
    r.bar.style.width = (100 * (s[1] - s[0]) / total) + '%';
    r.row.title = normRole(j.role) + ' ' + shortOf(j) + ': ' + String(j.summary || '') + ' (' + stateKey(j) + ', ' + fmtDur((s[1] - s[0]) / 1000) + ')';
  });
}
function setTimeline(on) {
  timelineOn = on; tlKey = '';
  $('bView').setAttribute('aria-pressed', timelineOn ? 'true' : 'false'); $('bView').textContent = timelineOn ? 'office' : 'timeline';
  $('timeline').hidden = !timelineOn; $('stage').style.display = timelineOn ? 'none' : '';
  if (timelineOn) renderTimeline(); else layout();
  writeHash();
}
$('bView').addEventListener('click', () => setTimeline(!timelineOn));

/* ------------------------------------------------------------ notifications (opt in) */
// A browser notification when a job finishes, fails or gets blocked while this tab is in the background. It carries
// only the role, the short id and the state, never the prompt or the log. The choice is the one value kept in localStorage.
let notifyOn = false, notifyMsg = '', prevKeys = null;
const NOTIFY_KEY = 'krOfficeNotify';
function setNotify(on) {
  notifyOn = on;
  try { localStorage.setItem(NOTIFY_KEY, on ? '1' : '0'); } catch (e) { /* storage may be blocked: the choice then lasts for this page only */ }
  const b = $('bNotify'); b.textContent = 'notify: ' + (on ? 'on' : 'off'); b.setAttribute('aria-pressed', on ? 'true' : 'false');
}
function say(msg) { notifyMsg = msg; $('fInfo').textContent = msg; if (msg) setTimeout(() => { if (notifyMsg === msg) { notifyMsg = ''; updateFilterInfo(); } }, 6000); }
$('bNotify').addEventListener('click', () => {
  if (notifyOn) { setNotify(false); return; }
  if (!('Notification' in window)) { say('This browser has no notifications.'); return; }
  if (Notification.permission === 'denied') { say('Notifications are blocked for this page in the browser settings.'); return; }
  if (Notification.permission === 'granted') { setNotify(true); return; }
  Notification.requestPermission().then(p => { if (p === 'granted') setNotify(true); else say('Notifications were not allowed.'); });
});
try { if (localStorage.getItem(NOTIFY_KEY) === '1' && 'Notification' in window && Notification.permission === 'granted') setNotify(true); } catch (e) { /* no storage */ }
function notifyChanges(list) {   // compares each job's state with the last poll; the first poll only records them
  const now = new Map(list.map(j => [j.id, stateKey(j)]));
  if (prevKeys && notifyOn && (document.hidden || !document.hasFocus()) && 'Notification' in window && Notification.permission === 'granted') {
    list.forEach(j => {
      const k = now.get(j.id), was = prevKeys.get(j.id);
      if (k === was || (k !== 'done' && k !== 'failed' && k !== 'blocked')) return;
      if (was === undefined && k !== 'failed') return;   // a job that first shows up already done is not news
      try {
        const why = k === 'failed' ? exitShort(j.exit_code) : '';
        new Notification('kr job ' + shortOf(j) + ' ' + k, { body: normRole(j.role) + (why ? ', ' + why : ''), tag: 'kr-' + j.id });
      } catch (e) { /* a blocked or unsupported notification is not worth an error */ }
    });
  }
  prevKeys = now;
}

let boardsKey = '';
function renderBoards() {
  const key = selected + '|' + JSON.stringify(filters) + '|' + JSON.stringify(Array.from(jobsById.values()));
  if (key === boardsKey) return;   // nothing changed: keep hover and focus state
  boardsKey = key;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
  const jobs = Array.from(jobsById.values()).filter(jobMatches);
  const by = { prog: [], block: [], done: [], fail: [] };
  jobs.forEach(j => by[bucket(j)].push(j));
  COLS.forEach(c => {
    const { cards, n } = colBoxes[c.key], list = by[c.key];
    n.textContent = String(list.length);
    const keep = cards.scrollTop;
    cards.textContent = '';
    if (!list.length) { const e = document.createElement('div'); e.className = 'empty'; e.textContent = filterActive() ? 'no match: clear the filters' : 'nothing here'; cards.appendChild(e); }
    list.forEach(j => {
      const role = normRole(j.role);
      const b = document.createElement('button'); b.type = 'button'; b.className = 'note' + (selected === j.id ? ' sel' : '');
      b.style.background = NOTE_BG[role]; b.style.color = NOTE_TEXT[role];
      const id = document.createElement('b'); id.textContent = shortOf(j) + (j.role_source === 'inferred' ? '?' : '') + (j.error ? ' !' : '');
      const sm = document.createElement('span'); sm.textContent = String(j.summary || '').slice(0, 60);
      b.title = role + ' ' + shortOf(j) + ': ' + String(j.summary || '') + (j.error ? ' (' + String(j.error) + ')' : '')
        + (j.state === 'finished' && j.error_line ? ' | ' + String(j.error_line) : '') + (j.activity === 'blocked' && j.blocked_last ? ' | blocked: ' + String(j.blocked_last) : '');
      b.dataset.focusKey = 'note:' + j.id;
      b.setAttribute('aria-pressed', selected === j.id ? 'true' : 'false');
      b.appendChild(id); b.appendChild(sm);
      b.addEventListener('click', () => select(j.id));
      const li = document.createElement('div'); li.setAttribute('role', 'listitem'); li.className = 'li'; li.appendChild(b);
      cards.appendChild(li);
    });
    cards.scrollTop = keep;
  });
  const pr = $('prCards'); const keep = pr.scrollTop; pr.textContent = '';
  const withBranch = jobs.filter(j => typeof j.branch === 'string' && j.branch);
  if (!withBranch.length) { const e = document.createElement('div'); e.className = 'empty'; e.style.color = '#2a1a0c'; e.textContent = filterActive() ? 'no match: clear the filters' : 'no pushed branches yet'; pr.appendChild(e); }
  withBranch.forEach(j => {
    const [label, cls] = pinState(j);
    const card = document.createElement('div'); card.className = 'pin ' + cls;
    const br = document.createElement('div'); br.className = 'br'; br.textContent = j.branch; br.title = j.branch;
    const meta = document.createElement('div'); meta.className = 'meta';
    const idb = document.createElement('button'); idb.type = 'button'; idb.textContent = shortOf(j); idb.title = 'Open job panel';
    idb.dataset.focusKey = 'pin:' + j.id;
    idb.addEventListener('click', () => select(j.id));
    const st = document.createElement('span'); st.textContent = label;
    meta.appendChild(idb); meta.appendChild(st);
    card.appendChild(br); card.appendChild(meta);
    const size = diffText(j.result && j.result.diff), tests = testsText(j.tests);
    if (size || tests) { const d = document.createElement('div'); d.className = 'diff'; d.textContent = [size, tests ? 'tests: ' + tests : ''].filter(Boolean).join(' | '); card.appendChild(d); }
    const links = j.links && typeof j.links === 'object' ? j.links : {};
    const kind = safeGithubUrl(links.pr) ? 'pr' : (safeGithubUrl(links.compare) ? 'compare' : null);
    if (kind) {
      const href = safeGithubUrl(links[kind]), repoName = linkRepo(href);
      const a = document.createElement(trustedRepos.length && !trustedRepos.includes(repoName) ? 'span' : 'a'); a.className = 'open';
      if (a.tagName === 'A') {   // a link to a repository other than this folder's remotes is plain text: the job wrote it
        a.textContent = 'Open ' + repoName + ' ' + kind; a.href = href;
        a.target = '_blank'; a.rel = 'noopener noreferrer'; a.title = href + ' (from the job\'s own files)';
      } else {
        a.style.background = '#6b4a1a'; a.textContent = 'unverified link to ' + repoName; a.title = href + ' (not a remote of this folder; not linked)';
      }
      card.appendChild(a);
    }
    pr.appendChild(card);
  });
  pr.scrollTop = keep;
  if (focused) {   // the buttons were rebuilt: give focus back to the same job's button
    const again = Array.from(document.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === focused);
    if (again && document.activeElement !== again) again.focus({ preventScroll: true });
  }
}

/* ------------------------------------------------------------ layout: integer scale where possible */
function layout() {
  const st = $('stage');
  const cs = getComputedStyle(st);
  const availW = st.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const availH = st.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
  DPR = window.devicePixelRatio || 1;
  const fit = Math.max(DPR, Math.min(availW * DPR / W, availH * DPR / H));   // never below 1 CSS px per logical px: the stage scrolls instead of clipping
  const k = Math.floor(fit);
  // keep an integer factor when it uses most of the room, else fill the window with a fractional one
  let s = k >= 1 && (k / fit) * (k / fit) >= 0.8 ? k : fit;
  const pw = Math.max(1, Math.floor(W * s));
  s = pw / W;
  const ph = Math.max(1, Math.round(H * s));
  if (cv.width === pw && cv.height === ph && SC === s) return;
  SC = s; cv.width = pw; cv.height = ph; bg.width = pw; bg.height = ph;
  cv.style.width = pw / DPR + 'px'; cv.style.height = ph / DPR + 'px';
  const w = $('world'); w.style.width = pw / DPR + 'px'; w.style.height = ph / DPR + 'px';
  w.style.setProperty('--u', (s / DPR) + 'px');
  grayCache.clear(); fontCtx = null;   // resizing a canvas resets its state, font included
  bgReady = false;
}
window.addEventListener('resize', layout);
if (window.ResizeObserver) new ResizeObserver(layout).observe($('stage'));

/* ------------------------------------------------------------ input */
function toLogical(ev) {
  const r = cv.getBoundingClientRect();
  return { x: (ev.clientX - r.left) / r.width * W, y: (ev.clientY - r.top) / r.height * H };
}
function hit(p) {
  let best = null;
  chars.forEach(c => {
    if (p.x >= c.x - 10 && p.x <= c.x + 10 && p.y >= c.y - 28 && p.y <= c.y + 22) { if (!best || c.y > best.y) best = c; }
  });
  return best;
}
cv.addEventListener('click', ev => { const c = hit(toLogical(ev)); if (c) select(c.id); });
cv.addEventListener('mousemove', ev => {
  const c = hit(toLogical(ev)); cv.style.cursor = c ? 'pointer' : 'default';
  const j = c && jobsById.get(c.id);
  cv.title = j ? String(j.prompt || j.summary || '').slice(0, 600) : '';   // native tooltip, text only
});
function isTyping(el) { return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable === true); }
function navOrder() { return order.filter(id => jobMatches(jobsById.get(id) || {})); }   // the jobs the keys number: those the filters show
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
    const el = document.activeElement;
    if (isTyping(el)) {   // Escape in a field clears or leaves the field; it must not close the panel
      if (el.id === 'fText' && el.value) { el.value = ''; filters.text = ''; applyFilters(); } else if (el.id === 'lSearch' && el.value) { el.value = ''; setLogQuery(''); } else el.blur();
      return;
    }
    closePanel(); return;
  }
  if (ev.ctrlKey || ev.metaKey || ev.altKey || isTyping(document.activeElement)) return;
  const nav = navOrder();
  if (/^[1-9]$/.test(ev.key)) { const id = nav[Number(ev.key) - 1]; if (id) select(id); }
  else if (ev.key === '/') { ev.preventDefault(); $('fText').focus(); }
  else if (ev.key === 't') setTimeline(!timelineOn);
  else if (ev.key === 'r') { forceFresh = true; pollJobs(); }   // read the list now, not at the next slow poll
  else if (ev.key === 'j' || ev.key === 'k') {   // next or previous job among those the filters show
    if (!nav.length) return;
    const at = nav.indexOf(selected), step = ev.key === 'j' ? 1 : -1;
    select(nav[at < 0 ? (step > 0 ? 0 : nav.length - 1) : (at + step + nav.length) % nav.length]);
  }
});

if (readHash()) setTimeline(true);
refreshFilterOptions();
/* ------------------------------------------------------------ main loop */
let lastT = performance.now(), lastDraw = 0;
const FRAME_MS = 33;        // 30 frames a second is plenty for this pixel art, and halves the work of a 60 Hz screen
const IDLE_FRAME_MS = 100;  // nothing runs and nobody walks: only the breathing is left
function busy() {
  for (const c of chars.values()) if (c.walking || c.leaving) return true;
  for (const j of jobsById.values()) if (j.state === 'running') return true;   // a stale job is drawn grey and still
  return false;
}
function frame(now) {
  if (timelineOn) { setTimeout(() => requestAnimationFrame(frame), 250); return; }   // nothing to draw behind the timeline
  if (!REDUCED && now - lastDraw < (busy() ? FRAME_MS : IDLE_FRAME_MS) - 2) { requestAnimationFrame(frame); return; }
  lastDraw = now;
  const dt = Math.min(0.1, (now - lastT) / 1000); lastT = now;
  updateChars(dt);
  render(REDUCED ? 0 : now / 1000);
  if (REDUCED) setTimeout(() => requestAnimationFrame(frame), 500); else requestAnimationFrame(frame);
}
function start() {
  layout(); pollJobs();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { pollJobs(); if (logFor) { clearTimeout(logTimer); pollLog(logGen); } } });
  setInterval(updateHeader, 1000);
  requestAnimationFrame(frame);
}
if (DEMO) {   // the demo data is a separate file that only ?demo=1 loads; the page's script nonce lets it run
  const demo = document.createElement('script');
  demo.src = '/static/demo.js'; demo.nonce = SCRIPT_NONCE;
  demo.onload = start;
  demo.onerror = () => { apiError = 'demo data failed to load'; start(); };
  document.head.appendChild(demo);
} else start();
if (window.__krTest) window.__krTest({ api, copy, jobMatches, filters, notifyChanges, setNotify, say });   // test hook: a no-op in the browser
})();
