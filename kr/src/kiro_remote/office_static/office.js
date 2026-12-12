'use strict';
(function () {
const SCRIPT_NONCE = (document.currentScript && document.currentScript.nonce) || '';
const OW = 800, H = 390;   // the whole world is the office: 800 x 390 logical pixels (a 40 px back wall, then the rooms)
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
// A room sign: light text on a dark plate (contrast 4.5:1 or more on any floor; THEME.signInk and THEME.signPlate).
function sign(str, x, y, size, align) {
  setFont(g, size);
  const w = Math.ceil(g.measureText(str).width) + 4, h = Math.ceil(size) + 3;
  const x0 = align === 'left' ? x - 2 : x - w / 2;
  R(x0, y - h / 2, w, h, THEME.signPlate);
  T(str, align === 'left' ? x0 + 2 : x, y + 0.3, THEME.signInk, size, align);
}
function normRole(r) { return r === 'judge' ? 'board' : (ROLES.indexOf(r) >= 0 ? r : 'dev'); }
// What an exit code means (docs/troubleshooting.md has the full table). Short form for pins, long form for the panel.
const EXIT_SHORT = { 1: 'error', 2: 'not run', 3: 'no key', 4: 'setup', 5: 'not pushed', 6: 'guard', 124: 'timeout', 130: 'interrupted', 137: 'killed', 143: 'cancelled' };
const EXIT_LONG = { 0: 'finished', 1: 'the agent or the command returned an error', 2: 'kr-remote could not run it (see the log)', 3: 'no API key for the engine (for kiro, run kr keys)',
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
addSlot('ceo', 88, 118, 70);
for (let i = 0; i < 7; i++) addSlot('board', 214 + i * 38, 106, 38);
// Desk rows are 45 px apart. A desk overlay (label, status icon, interns) sits side by side in the band
// DESK_OVERLAY.top..bottom below the slot's y, so it must stay shorter than that pitch.
const DESK_ROWS = [222, 267, 312, 357], DESK_OVERLAY = { top: 10, bottom: 32 };
DESK_ROWS.slice(0, 3).forEach(y => [58, 160, 262, 364, 466].forEach(x => addSlot('dev', x, y, 40)));
[58, 160, 262, 364, 466].forEach(x => addSlot('hot', x, DESK_ROWS[3], 36));
[546, 628, 710].forEach(x => addSlot('qa', x, 122, 54));
addSlot('research', 650, 248, 46); addSlot('research', 744, 248, 46);
addSlot('ops', 650, 362, 48); addSlot('ops', 744, 362, 48);
for (let i = 0; i < 9; i++) addSlot('lobby', 548 + (i % 3) * 14, 282 + Math.floor(i / 3) * 24, 0, false);
const DOOR = { x: 560, y: 388 };
const LOBBY_SLOTS = SLOTS.filter(s => s.pool === 'lobby'), LOBBY_LABEL_X = 560, LOBBY_LABEL_TOP = 286, LOBBY_LABEL_PITCH = 10;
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
  b.clearRect(0, 0, OW, H);
  const rc = (x, y, w, h, c) => R(x, y, w, h, c);
  // wooden floor
  for (let y = 40; y < H; y += 8) {
    for (let x = -((y / 8 % 3) * 20); x < OW; x += 60) {
      const v = hashStr(x + ',' + y) % 5;
      rc(x, y, 59, 7, ['#c68b52', '#bf834b', '#cb9358', '#b97c45', '#c48850'][v]);
      rc(x, y + 7, 60, 1, '#8f5f33'); rc(x + 59, y, 1, 8, '#8f5f33');
      rc(x + 6 + v * 7, y + 3, 9, 1, '#00000010');
    }
  }
  // top wall: a low back wall; a plain strip of wall
  rc(0, 0, OW, 40, '#5b4a68');
  for (let x = 0; x < OW; x += 16) rc(x, 0, 1, 34, '#00000014');
  rc(0, 34, OW, 6, '#3a2c46'); rc(0, 33, OW, 1, '#7a6a8a');
  // CEO office carpet
  rc(0, 40, 170, 140, '#7a2f3b'); for (let x = 0; x < 170; x += 4) rc(x, 40, 2, 140, '#00000012');
  rc(24, 76, 128, 96, '#9a4150'); rc(27, 79, 122, 90, '#8a3646');
  // boardroom floor
  rc(172, 40, 308, 140, '#b6a5cc');
  for (let y = 40; y < 180; y += 8) for (let x = 172 + ((y / 8) % 2) * 8; x < 480; x += 16) rc(x, y, 8, 8, '#a695be');
  rc(196, 86, 270, 5, '#00000018');
  rc(194, 117, 268, 4, '#0000002a');
  // QA lab floor
  rc(480, 40, 320, 140, '#c4e3d6');
  for (let y = 40; y < 180; y += 8) for (let x = 480 + ((y / 8) % 2) * 8; x < 800; x += 16) rc(x, y, 8, 8, '#b2d6c7');
  // dev floor mats
  DESK_ROWS.forEach(y => [58, 160, 262, 364, 466].forEach(x => rc(x - 46, y - 14, 92, 36, '#00000012')));
  rc(0, 182, 530, 3, '#00000020');
  // library carpet
  rc(590, 180, 210, 106, '#2f5a45'); for (let y = 180; y < 286; y += 4) rc(590, y, 210, 1, '#00000014');
  // ops floor
  rc(590, 286, 210, 104, '#3c434d'); for (let y = 286; y < H; y += 8) rc(590, y, 210, 1, '#2d333b'); for (let x = 590; x < 800; x += 8) rc(x, 286, 1, 104, '#2d333b');
  // lobby rug and door
  rc(536, 270, 50, 120, '#6a4a34'); rc(539, 273, 44, 114, '#7a5640');
  rc(536, 386, 48, 4, '#2a2230'); rc(540, 388, 40, 2, '#5a3a2a');
  // dividers (low walls with gaps)
  rc(168, 40, 4, 90, '#3a2c46'); rc(168, 160, 4, 20, '#3a2c46');
  rc(478, 40, 4, 60, '#3a2c46'); rc(478, 132, 4, 48, '#3a2c46');
  rc(586, 180, 4, 70, '#3a2c46'); rc(586, 282, 4, 108, '#3a2c46');
  rc(590, 282, 80, 4, '#3a2c46'); rc(700, 282, 100, 4, '#3a2c46');
  rc(0, 0, 4, H, '#4a3b57'); rc(OW - 4, 0, 4, H, '#4a3b57'); rc(0, H - 4, 536, 4, '#4a3b57'); rc(584, H - 4, OW - 584, 4, '#4a3b57');
  // CEO bookshelf + window
  rc(8, 46, 44, 24, '#4b2e1a'); for (let i = 0; i < 2; i++) { rc(10, 48 + i * 11, 40, 9, '#2e1b0f'); for (let k = 0; k < 9; k++) rc(11 + k * 4.4, 49 + i * 11, 3, 7, hsl(hashStr('bk' + i + k) % 360, 55, 50)); }
  rc(118, 46, 40, 24, '#9fd0f0'); rc(118, 46, 40, 2, '#fff8'); rc(137, 46, 2, 24, '#e8e0d0'); rc(118, 57, 40, 2, '#e8e0d0');
  // projector screen in boardroom
  rc(250, 44, 140, 26, '#eef0f2'); rc(250, 44, 140, 1, '#999'); for (let i = 0; i < 4; i++) rc(258, 49 + i * 4.8, 50 + (i % 2) * 40, 1.8, '#7a8fb0');
  rc(340, 52, 36, 12, '#7bc4a0');
  // coffee machine in QA
  rc(486, 46, 30, 22, '#6b4a30'); rc(488, 44, 26, 16, '#2b2f36'); rc(492, 48, 8, 6, '#7ec8e3'); rc(504, 49, 6, 3, '#e74c3c');
  rc(493, 60, 6, 6, '#fff'); rc(494, 61, 4, 3, '#6b3b1a');
  // QA lab back wall: the task whiteboard and the pull request corkboard (m-boards.js) hang at x 528..722, y 44..90
  // plants
  const plants = [[176, 172], [8, 172], [474, 172], [792, 172], [584, 176], [584, 350], [530, 376], [794, 384], [160, 376]];
  plants.forEach(p => {
    rc(p[0] - 4, p[1] - 3, 8, 7, '#a0522d'); rc(p[0] - 5, p[1] - 4, 10, 2, '#b8693a');
    rc(p[0] - 5, p[1] - 12, 4, 9, '#2e8b3a'); rc(p[0] + 1, p[1] - 12, 4, 9, '#3aa04a'); rc(p[0] - 2, p[1] - 15, 4, 10, '#46b857');
  });
  // library shelves
  rc(598, 184, 196, 24, '#4b2e1a');
  for (let sh = 0; sh < 2; sh++) { rc(600, 186 + sh * 11, 192, 9, '#2e1b0f'); for (let k = 0; k < 40; k++) { const hh = 5 + (hashStr('s' + sh + k) % 4); rc(601 + k * 4.75, 195 + sh * 11 - hh, 3.6, hh, hsl(hashStr('b' + sh + k) % 360, 50, 48)); } }
  // server racks
  for (let i = 0; i < 7; i++) {
    const x = 604 + i * 27;
    rc(x, 290, 22, 36, '#1d2127'); rc(x + 1, 291, 20, 34, '#2b3139');
    for (let u = 0; u < 6; u++) { rc(x + 2, 293 + u * 5.2, 18, 4, '#3a424d'); rc(x + 3, 294 + u * 5.2, 2, 2, '#444'); }
  }
  // room signs
  sign('CEO CORNER OFFICE', 88, 78, 6);
  sign('BOARDROOM', 178, 51, 5.5, 'left');
  sign('QA LAB', 762, 78, 6);
  sign('DEV OPEN SPACE', 160, 191, 6);
  sign('HOT DESKS', 28, 341, 5);
  sign('RESEARCH LIBRARY', 596, 214, 5, 'left');
  sign('OPS', 695, 333, 6);
  sign('LOBBY', 561, 276, 5);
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
  const label = num + c.job.short;  // an inferred role is named in the hover card and the panel, not on the desk
  let w = labelWidths.get(label);   // the width only depends on the text
  if (w === undefined) {
    if (labelWidths.size >= 500) labelWidths.clear();
    setFont(ctx, 7);
    w = Math.ceil(ctx.measureText(label).width) + 6; labelWidths.set(label, w);
  }
  const lx = lobby ? LOBBY_LABEL_X : x;
  R(lx - w / 2, base, w, 10, selected === c.id ? '#ffd58a' : '#1b1620e6');   // 7 px type: readable when the 800 px world is scaled to the stage
  R(lx - w / 2, base, 2, 10, ROLE_COL[normRole(c.job.role)]);
  T(label, lx + 1, base + 5.3, selected === c.id ? '#1b1620' : '#f2ead8', 7);
  const sideBySide = !!(c.slot && c.slot.desk && (c.slot.pool === 'dev' || c.slot.pool === 'hot'));
  if (sideBySide) drawIndicators(c, t, Math.ceil(w / 2) + 4, base + 5);   // right of the label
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
  ceo: { x: 88, y: 156, lines: ['CEO: vacant', '(kr run --role ceo)'] },
  board: { x: 338, y: 146, lines: ['Board: vacant', '(kr run --role board)'] },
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
  runLayer('drawBehind', t);   // modules: after the background and furniture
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
  sceneItems.forEach(r => { if (r.mod.state === 'ok') add(typeof r.item.y === 'function' ? Number(guardY(r)) : r.item.y, 3, r, null); });
  items.sort((a, b) => a.y - b.y);
  items.forEach(i => {
    if (i.kind === 0) { if (!i.s.occ) drawChair(i.s.x, i.s.y); }
    else if (i.kind === 1) { drawDesk(i.s, i.c, t); if (i.c && i.c.drawnSeated) drawHands(i.c, t); }
    else if (i.kind === 3) drawSceneItem(i.s, t);
    else drawChar(i.c, t);
  });
  drawVacantSign('ceo'); drawVacantSign('board');
  // glass wall of the boardroom in front of the table
  R(172, 176, 308, 3, '#9fd8ee66'); R(172, 40, 2, 139, '#9fd8ee88'); R(478, 40, 2, 139, '#9fd8ee88');
  ctx.save(); ctx.globalAlpha = 0.12; ctx.fillStyle = '#9fd8ee'; ctx.fillRect(172, 40, 308, 138);
  ctx.globalAlpha = 0.2; ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.moveTo(190, 178); ctx.lineTo(210, 178); ctx.lineTo(260, 40); ctx.lineTo(240, 40); ctx.fill();
  ctx.beginPath(); ctx.moveTo(280, 178); ctx.lineTo(290, 178); ctx.lineTo(330, 40); ctx.lineTo(320, 40); ctx.fill();
  ctx.restore();
  const nav = navOrder();
  chars.forEach(c => drawOverlay(c, t, nav.indexOf(c.id)));
  runLayer('drawFront', t);   // modules: after the characters and their overlays
  drawRegionFocus();
}
function guardY(r) { let y = 0; guard(r.mod, 'the y of a scene item', () => { y = r.item.y(); }); return isFinite(y) ? y : 0; }

/* ------------------------------------------------------------ header / panel */
/* One function counts the jobs by state. The header, the tab title and the task board all call it, so they cannot disagree.
   It counts the loaded jobs (what /api/jobs returned), never "today": a surface that says "loaded" is right by construction.
   stale jobs are their own count; the board shows them in its active column (running + stale). */
function stateCounts(list) {
  const c = { running: 0, blocked: 0, failed: 0, done: 0, stale: 0, total: 0 };
  (list || Array.from(jobsById.values())).forEach(j => { c[stateKey(j)]++; c.total++; });
  return c;
}
const hiddenChip = document.createElement('span');
const HEADER_STATES = [['running', '#3d8bd9'], ['blocked', '#e8a43a'], ['failed', '#d94141'], ['done', '#1fbf4a']];
const cntBtns = {};
(function () {
  const box = $('counts');
  HEADER_STATES.concat([['stale', '#8a909a']]).forEach(([k, col]) => {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'cnt'; b.dataset.state = k;
    const d = document.createElement('span'); d.className = 'dot'; d.style.background = col;
    const t = document.createTextNode(k + ' 0');
    b.appendChild(d); b.appendChild(t); box.appendChild(b);
    b.addEventListener('click', () => setStateFilter(filters.state === k ? '' : k));
    cntBtns[k] = { b, t };
  });
  hiddenChip.className = 'more-hidden'; box.appendChild(hiddenChip);
})();
function setStateFilter(k) {
  filters.state = k; refreshFilterOptions(); $('fState').value = k; applyFilters();
}
function updateHeader() {
  $('dev').textContent = 'developer: ' + developer;
  const counts = stateCounts();   // every listed job, with or without a desk character
  let hidden = 0;
  jobsById.forEach((j, id) => { if (!chars.has(id) && !left.has(id)) hidden++; });
  Object.keys(cntBtns).forEach(k => {
    const { b, t } = cntBtns[k], n = counts[k], v = k + ' ' + n;
    if (t.data !== v) t.data = v;
    const z = n === 0; if (b.classList.contains('zero') !== z) b.classList.toggle('zero', z);
    b.hidden = k === 'stale' && !n && filters.state !== 'stale';   // stale is shown only when there is one
    const on = filters.state === k ? 'true' : 'false'; if (b.getAttribute('aria-pressed') !== on) b.setAttribute('aria-pressed', on);
    b.title = 'Show only ' + k + ' jobs' + (filters.state === k ? ' (pressed: click to show all)' : '');
  });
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
  const c = stateCounts(), parts = [];
  ['running', 'blocked', 'failed'].forEach(k => { if (c[k]) parts.push(c[k] + ' ' + k); });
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
  p.then(d => { sessionInfo = d && Array.isArray(d.sessions) ? d : null; if (sessionInfo) { try { diffSessions(sessionInfo); } catch (e) { console.error('kr office: the session diff failed: ' + (e && e.message)); } } trustedRepos = d && Array.isArray(d.trusted_repos) ? d.trusted_repos.filter(x => typeof x === 'string') : []; updateHint(); }).catch(() => { sessionInfo = null; updateHint(); });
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
function healthLines() {   // problems only: a session near the 8 h limit, a late heartbeat. Normal state says nothing (the health chip covers it).
  const lines = [];
  const alive = sessionInfo ? sessionInfo.sessions.filter(s => s.probably_alive) : [];
  alive.forEach(s => {
    const age = typeof s.age_seconds === 'number' ? s.age_seconds : null;
    if (age !== null && age >= SESSION_MAX_SECONDS - NEAR_END_SECONDS) lines.push('session ' + String(s.id).slice(0, 12) + ' is up ' + fmtDur(age) + ' and ends at 8 h');
  });
  let late = 0;
  jobsById.forEach(j => {
    if (j.state === 'finished' || j.state === 'stale') return;
    if (typeof j.beat_age === 'number' && j.beat_age > LATE_BEAT_SECONDS) late++;
  });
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
    if (d === null) { lastOk = Date.now(); apiError = null; jobsStale = false; emitTick(false); return; }   // 304: the list did not change
    jobsEtag = lastEtag; jobsEtagFor = askedFor;
    developer = String(d.developer || '-'); lastOk = Date.now(); apiError = null;
    jobTotal = Number(d.total) || 0; jobsStale = false;
    polledAt = Number(d.generated_at) || Date.now() / 1000;
    const list = Array.isArray(d.jobs) ? d.jobs : [];
    notifyChanges(list);
    sync(list);
    refreshFilterOptions();
    renderBoards();
    renderBatchStrip(); renderTimeline(); pollSession();
    if (pendingJob) { const want = pendingJob; pendingJob = null; if (jobsById.has(want)) select(want); else writeHash(); }   // a job named in the address
    if (selected && !jobsById.has(selected)) closePanel();   // the job left the list; stop polling its log
    else if (selected) fillPanel();
    emitPoll(list, askedFor);   // the events of this poll, after the page is up to date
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
function stateLine(j) {   // [what is wrong, in one line; what to do] for the state box at the top of the panel
  const k = stateKey(j);
  if (k === 'failed') return [reasonOf(j), exitNext(j.exit_code)];
  if (k === 'blocked') {
    const g = j.result && j.result.counts && j.result.counts.guard && j.result.counts.guard.length ? j.result.counts.guard[j.result.counts.guard.length - 1] : null;
    return [reasonOf(j), g && g.hint ? String(g.hint) : 'the guard refused a command: the kr-guard BLOCKED line in the log says which'];
  }
  if (k === 'stale') return [reasonOf(j), 'the job has probably stopped (its session may have ended): kr logs shows the end of the log'];
  if (k === 'done') return ['finished, exit code 0', ''];
  return [String(j.activity || 'working'), ''];
}
function fillPanel() {
  const j = jobsById.get(selected); if (!j) return;
  const role = normRole(j.role), k = stateKey(j);
  // top: the title, the state with its why, the branch, the run time and tests
  $('pTitle').textContent = String(j.summary || j.prompt || '').split('\n')[0] || (role + ' ' + shortOf(j));
  $('pSub').textContent = role + ' ' + shortOf(j);
  const st = $('pState'); st.textContent = '';
  st.className = k;
  const kw = document.createElement('span'); kw.className = 'k'; kw.textContent = k;
  const [why, todo] = stateLine(j);
  st.appendChild(kw); st.appendChild(document.createTextNode(why ? ': ' + why : ''));
  if (todo) { const t = document.createElement('span'); t.className = 'todo'; t.textContent = (k === 'failed' || k === 'blocked' || k === 'stale' ? 'what to do: ' : '') + todo; st.appendChild(t); }
  const br = $('pBranch'); br.textContent = '';
  if (j.branch) {
    br.appendChild(document.createTextNode('branch ' + String(j.branch) + (j.branch_source === 'result' ? ' (from result.json)' : '')));
    const lk = boardLink(j);
    if (lk) { const a = linkEl(lk, 'link'); br.appendChild(a); }
  }
  const saved = resultText(j.result);
  if (saved) { const w = document.createElement('div'); w.textContent = 'saved work: ' + saved; br.appendChild(w); }
  br.hidden = !br.firstChild;
  const run = $('pRun'); run.textContent = '';
  run.appendChild(document.createTextNode((k === 'done' || k === 'failed' ? 'ran for ' : (k === 'stale' ? 'ran until last heartbeat ' : 'running for '))));
  elapsedDd = document.createElement('span'); run.appendChild(elapsedDd);
  const tests = testsText(j.tests);
  if (tests) run.appendChild(document.createTextNode(' | tests: ' + tests));
  // details: everything else, collapsed
  $('pSummary').textContent = j.prompt || j.summary || '';
  const dl = $('pInfo'); dl.textContent = '';
  row(dl, 'role', role + (j.role_source === 'inferred' ? ' (inferred from the ' + (j.mode === 'exec' ? 'command' : 'prompt') + ')' : ''));
  row(dl, 'mode', String(j.mode)); row(dl, 'repo', j.repo || '-');
  if (j.engine) row(dl, 'engine', String(j.engine) + (j.engine_unavailable ? ' (unavailable: ' + (j.engine_unavailable.message || j.engine_unavailable.reason) + ')' : ''));
  row(dl, 'state', String(j.state) + ' (' + String(j.activity) + ')');
  row(dl, 'exit code', j.exit_code === null || j.exit_code === undefined ? '-' : String(j.exit_code) + (exitLong(j.exit_code) ? ' (' + exitLong(j.exit_code) + ')' : ''));
  row(dl, 'started', String(j.started_at || '-'));
  beatDd = j.state === 'finished' ? null : row(dl, 'heartbeat', '');
  if (j.batch) row(dl, 'batch', String(j.batch));
  if (j.error) row(dl, 'error', String(j.error));
  const changes = diffText(j.result && j.result.diff);
  if (changes) row(dl, 'changes', changes);
  if (j.result && j.result.diff && j.result.diff.subject) row(dl, 'last commit', String(j.result.diff.subject));
  if (j.model) row(dl, 'model', String(j.model));
  if (j.base) row(dl, 'base branch', String(j.base));
  if (j.resume_of) parentRow(dl, String(j.resume_of));
  const cnt = j.result && j.result.counts;
  row(dl, 'tools', String(j.tools));
  row(dl, 'sub-agents', String(j.subagents) + (j.subagent_names && j.subagent_names.length ? ': ' + j.subagent_names.join('; ') : ''));
  row(dl, 'blocked', String(j.blocked) + (j.blocked_last ? ': ' + j.blocked_last : ''));
  if (cnt && cnt.guard) cnt.guard.forEach(g => row(dl, 'guard block x' + g.count, g.msg + (g.hint ? ' (hint: ' + g.hint + ')' : '')));
  if (cnt && cnt.truncated) row(dl, 'counts', 'at least these numbers: only the first 64 MB of the log was counted');
  if (j.error_line) row(dl, 'last error', String(j.error_line));
  $('pNote').textContent = cnt ? 'The tool, sub-agent and block counts cover the whole log.'
    : 'The tool, sub-agent and block counts come from the last 16 KB of the log' + (j.state === 'finished' ? '.' : ' so far.');
  tickPanel();
  $('bAttach').textContent = 'kr attach'; $('bAttach').title = 'Copy: kr attach --job ' + shortOf(j);
  $('bLogs').textContent = 'kr logs'; $('bLogs').title = 'Copy: kr logs ' + shortOf(j);
  $('bCancel').textContent = 'kr cancel'; $('bCancel').title = 'Copy: kr cancel ' + shortOf(j); $('bCancel').hidden = j.state === 'finished';
  $('bResume').textContent = 'kr resume'; $('bResume').title = 'Copy: kr resume ' + shortOf(j); $('bResume').hidden = j.mode === 'exec';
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
  const showRepo = repos.size > 1 || !!filters.repo, showBatch = batches.size > 1 || !!filters.batch;   // a filter with one choice is noise
  if ($('lRepo').hidden === showRepo) $('lRepo').hidden = !showRepo;
  if ($('lBatch').hidden === showBatch) $('lBatch').hidden = !showBatch;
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
function applyFilters() { renderBoards(); updateFilterInfo(); renderBatchStrip(); renderTimeline(); updateHeader(); writeHash(); }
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
  ['off', 'debug'].forEach(k => { if (hashFlags.get(k)) h.set(k, hashFlags.get(k)); });   // the module flags survive the filters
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
  $('bView').textContent = timelineOn ? 'office' : 'timeline';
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
  const b = $('bNotify'); b.textContent = 'notify: ' + (on ? 'on' : 'off'); b.setAttribute('aria-checked', on ? 'true' : 'false');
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

function boardLink(j) {   // the pull request or compare link of a job: { kind, href, repo, trusted } or null (trusted: a remote of this folder, or no remotes known)
  const links = j.links && typeof j.links === 'object' ? j.links : {};
  const kind = safeGithubUrl(links.pr) ? 'pr' : (safeGithubUrl(links.compare) ? 'compare' : null);
  if (!kind) return null;
  const href = safeGithubUrl(links[kind]), repo = linkRepo(href);
  return { kind, href, repo, trusted: !(trustedRepos.length && !trustedRepos.includes(repo)) };
}
function linkEl(lk, cls) {   // an <a> for a link into a remote of this folder; a link to another repository is plain text: the job wrote it
  const a = document.createElement(lk.trusted ? 'a' : 'span'); a.className = cls;
  if (a.tagName === 'A') {
    a.textContent = 'Open ' + lk.repo + ' ' + lk.kind; a.href = lk.href;
    a.target = '_blank'; a.rel = 'noopener noreferrer'; a.title = lk.href + ' (from the job\'s own files)';
  } else {
    if (cls === 'open') a.style.background = '#6b4a1a';
    a.textContent = 'unverified link to ' + lk.repo; a.title = lk.href + ' (not a remote of this folder; not linked)';
  }
  return a;
}
let boardsKey = '', boardsVer = 0;   // boardsVer counts the rebuilds: the wall boards of m-boards.js redraw when it changes
function renderBoards() {
  renderAttention();
  const key = selected + '|' + JSON.stringify(filters) + '|' + JSON.stringify(Array.from(jobsById.values()));
  if (key === boardsKey) return;   // nothing changed: keep hover and focus state
  boardsKey = key; boardsVer++;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
  const jobs = Array.from(jobsById.values()).filter(jobMatches);
  const by = { prog: [], block: [], done: [], fail: [] };
  jobs.forEach(j => by[bucket(j)].push(j));
  const sc = stateCounts(jobs), colCount = { prog: sc.running + sc.stale, block: sc.blocked, done: sc.done, fail: sc.failed };   // the same count as the header
  $('wbTotal').textContent = sc.total + ' loaded' + (filterActive() ? ' (filtered)' : '');
  COLS.forEach(c => {
    const { cards, n } = colBoxes[c.key], list = by[c.key];
    n.textContent = String(colCount[c.key]);
    const keep = cards.scrollTop;
    cards.textContent = '';
    if (!list.length) { const e = document.createElement('div'); e.className = 'empty'; e.textContent = filterActive() ? 'no match: clear the filters' : 'nothing here'; cards.appendChild(e); }
    list.forEach(j => {
      const role = normRole(j.role);
      const b = document.createElement('button'); b.type = 'button'; b.className = 'note' + (selected === j.id ? ' sel' : '');
      b.style.background = NOTE_BG[role]; b.style.color = NOTE_TEXT[role];
      const id = document.createElement('b'); id.textContent = shortOf(j) + (j.error ? ' !' : '');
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
    const lk = boardLink(j);
    if (lk) card.appendChild(linkEl(lk, 'open'));
    pr.appendChild(card);
  });
  pr.scrollTop = keep;
  if (focused) {   // the buttons were rebuilt: give focus back to the same job's button
    const again = Array.from(document.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === focused);
    if (again && document.activeElement !== again) again.focus({ preventScroll: true });
  }
}

/* ------------------------------------------------------------ attention strip: the failed and blocked jobs, one line each */
const ATTN_MAX = 5;
function reasonOf(j) {   // one line: why a failed, blocked or stale job needs a look
  const k = stateKey(j);
  if (k === 'failed') {
    const code = j.exit_code, r = j.result && j.result.reason ? String(j.result.reason) : '';
    return (exitLong(code) ? 'exit ' + code + ': ' + exitLong(code) : (code === null || code === undefined ? 'failed' : 'exit ' + code)) + (r ? ' - ' + r : '');
  }
  if (k === 'blocked') return j.blocked_last ? 'blocked by the guard: ' + String(j.blocked_last) : 'blocked by the guard';
  if (k === 'stale') return 'no heartbeat lately, probably stopped';
  return '';
}
function attentionJobs() {   // failed first, then blocked; newest first inside each (job ids start with the start time)
  const rank = { failed: 0, blocked: 1 };
  return Array.from(jobsById.values()).filter(j => stateKey(j) in rank)
    .sort((a, b) => (rank[stateKey(a)] - rank[stateKey(b)]) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
}
let attnKey = '';
function renderAttention() {
  const box = $('attn'), list = attentionJobs();
  const key = list.map(j => j.id + stateKey(j) + '|' + (j.summary || '') + '|' + reasonOf(j)).join('\n') + '#' + selected;
  if (key === attnKey) return;
  attnKey = key;
  box.textContent = '';
  box.hidden = !list.length;
  if (!list.length) return;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
  list.slice(0, ATTN_MAX).forEach(j => {
    const k = stateKey(j), b = document.createElement('button'); b.type = 'button'; b.className = 'arow'; b.dataset.focusKey = 'attn:' + j.id;
    const mk = (cls, text) => { const e = document.createElement('span'); e.className = cls; e.textContent = text; return e; };
    b.appendChild(mk('st ' + k, k)); b.appendChild(mk('who', normRole(j.role) + ' ' + shortOf(j)));
    b.appendChild(mk('task', String(j.summary || ''))); b.appendChild(mk('why', reasonOf(j)));
    b.title = k + ' ' + normRole(j.role) + ' ' + shortOf(j) + ': ' + String(j.summary || '') + ' | ' + reasonOf(j);
    b.addEventListener('click', () => select(j.id));
    box.appendChild(b);
  });
  if (list.length > ATTN_MAX) {
    const rest = list.slice(ATTN_MAX), kinds = new Set(rest.map(stateKey)), first = stateKey(rest[0]);
    const m = document.createElement('button'); m.type = 'button'; m.className = 'more'; m.dataset.focusKey = 'attn:more';
    m.textContent = '+' + rest.length + ' more' + (kinds.size === 1 ? ' ' + first : '');
    m.title = 'Show only ' + first + ' jobs';
    m.addEventListener('click', () => setStateFilter(first));
    box.appendChild(m);
  }
  if (focused) { const again = Array.from(box.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === focused); if (again && document.activeElement !== again) again.focus({ preventScroll: true }); }
}

/* ------------------------------------------------------------ layout: integer scale where possible */
// The page's own task and pull request boards (#wb, #pr) are the fallback of the wall props (m-boards.js, pref "boards", #off=boards):
// while the props are not drawn (body class kr-boards-wall unset) the boards stand in a band above the office, BOARDS_BAND logical pixels high.
const BOARDS_BAND = 122;
const boardsAbove = () => (document.body.classList.contains('kr-boards-wall') ? 0 : BOARDS_BAND);
let boardsWasAbove = boardsAbove();
if (typeof MutationObserver === 'function') new MutationObserver(() => { const v = boardsAbove(); if (v !== boardsWasAbove) { boardsWasAbove = v; layout(); } }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
function layout() { layoutCanvas(); camReapply(); }
function layoutCanvas() {
  const st = $('stage');
  const cs = getComputedStyle(st);
  const availW = st.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const availH = st.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
  DPR = window.devicePixelRatio || 1;
  const fit = Math.max(DPR, Math.min(availW * DPR / OW, availH * DPR / (H + boardsAbove())));   // never below 1 CSS px per logical px: the stage scrolls instead of clipping
  const k = Math.floor(fit);
  // keep an integer factor when it uses most of the room, else fill the window with a fractional one
  let s = k >= 1 && (k / fit) * (k / fit) >= 0.8 ? k : fit;
  const pw0 = Math.max(1, Math.floor(OW * s));
  s = pw0 / OW;
  const ph0 = Math.max(1, Math.round(H * s));
  // sharp zoom: while the camera looks at a rect, the bitmap gets QZ times the pixels (the CSS size is unchanged), so the CSS zoom
  // lands 1:1 on device pixels and the world is redrawn at that scale instead of stretching a small bitmap
  const q = zoomQuality(QZ, pw0, ph0);
  const pw = Math.max(1, Math.floor(pw0 * q)), ph = Math.max(1, Math.round(ph0 * q));
  s = pw / OW;
  const cssW = pw0 / DPR + 'px', cssH = ph0 / DPR + 'px';
  const w = $('world');
  if (cv.width === pw && cv.height === ph && SC === s && w.style.width === cssW) return;
  SC = s; cv.width = pw; cv.height = ph; bg.width = pw; bg.height = ph;
  ctx.imageSmoothingEnabled = false; bg.getContext('2d').imageSmoothingEnabled = false;   // a resize resets the state; nothing here is ever resampled
  cv.style.width = cssW; cv.style.height = cssH;
  w.style.width = cssW; w.style.height = cssH;
  w.style.setProperty('--u', (pw0 / OW / DPR) + 'px');
  grayCache.clear(); fontCtx = null;   // resizing a canvas resets its state, font included
  bgReady = false;
}
const ZOOM_MAX_SIDE = 8192, ZOOM_MAX_PIXELS = 16e6;   // the bitmap stays within what a browser keeps (two canvases, 4 bytes a pixel)
let QZ = 1;
function zoomQuality(z, pw0, ph0) {
  if (!(z > 1)) return 1;
  return Math.max(1, Math.min(z, ZOOM_MAX_SIDE / pw0, Math.sqrt(ZOOM_MAX_PIXELS / (pw0 * ph0))));
}
function setZoomQuality(z) {   // redraw the world at the zoomed scale at once, so the resized canvas is never seen empty
  z = z > 1 ? Math.round(z * 100) / 100 : 1;
  if (z === QZ) return;
  QZ = z; layoutCanvas();
  if (typeof render === 'function' && !timelineOn) render(REDUCED ? 0 : performance.now() / 1000);
}
window.addEventListener('resize', layout);
if (window.ResizeObserver) new ResizeObserver(layout).observe($('stage'));

/* ------------------------------------------------------------ input */
function toLogical(ev) {
  const r = cv.getBoundingClientRect();
  return { x: (ev.clientX - r.left) / r.width * OW, y: (ev.clientY - r.top) / r.height * H };
}
function hit(p) {
  let best = null;
  chars.forEach(c => {
    if (p.x >= c.x - 10 && p.x <= c.x + 10 && p.y >= c.y - 28 && p.y <= c.y + 22) { if (!best || c.y > best.y) best = c; }
  });
  return best;
}
cv.addEventListener('click', ev => {
  const p = toLogical(ev), r = hitRegion(p);   // regions first, then the characters
  if (r) { fireRegion(r, 'mouse'); return; }
  const c = hit(p); if (c) select(c.id);
});
cv.addEventListener('mouseleave', () => hoverTo(null));
cv.addEventListener('mousemove', ev => {
  const p = toLogical(ev), r = hitRegion(p);
  hoverTo(r);
  if (r) { cv.style.cursor = r.cursor; cv.title = r.label; return; }
  const c = hit(p); cv.style.cursor = c ? 'pointer' : 'default';
  const j = c && jobsById.get(c.id);
  cv.title = j ? (j.engine ? '[' + j.engine + (j.engine_unavailable ? ', engine unavailable' : '') + '] ' : '') + String(j.prompt || j.summary || '').slice(0, 600) : '';   // native tooltip, text only
});
/* ------------------------------------------------------------ the More menu and the ? legend */
const menu = $('menu'), menuBtn = $('bMenu'), legend = $('legend'), helpBtn = $('bHelp');
const MENU_LABEL = { accountant: 'cost estimate', report: 'daily report', blueprint: 'flow blueprint', triage: 'failure triage' };
function menuItems() { return Array.from(menu.querySelectorAll('button')).filter(b => !b.hidden); }
function closeMenu(refocus) {
  if (menu.hidden) return;
  menu.hidden = true; menuBtn.setAttribute('aria-expanded', 'false');
  if (refocus) menuBtn.focus({ preventScroll: true });
}
function openMenu() {
  const box = $('menuModules'); box.textContent = '';
  OPTIONAL.forEach(o => {   // the module dialogs that can be opened from here (they are also in settings)
    const m = modules.find(x => x.name === o[0]);
    if (!(m && m.state === 'ok' && typeof m.def.open === 'function')) return;
    const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.textContent = MENU_LABEL[o[0]] || o[0];
    b.addEventListener('click', () => { guard(m, 'open', () => m.def.open()); });
    box.appendChild(b);
  });
  toggleLegend(false, false);
  menu.hidden = false; menuBtn.setAttribute('aria-expanded', 'true');
  const first = menuItems()[0]; if (first) first.focus({ preventScroll: true });
}
menuBtn.addEventListener('click', () => { if (menu.hidden) openMenu(); else closeMenu(true); });
menuBtn.addEventListener('keydown', ev => { if (ev.key === 'ArrowDown' && menu.hidden) { ev.preventDefault(); openMenu(); } });
menu.addEventListener('click', ev => { if (ev.target.closest && ev.target.closest('button')) closeMenu(true); }, true);   // capture: focus is back on the button before the action runs
menu.addEventListener('keydown', ev => {
  const items = menuItems(), at = items.indexOf(document.activeElement);
  if (ev.key === 'ArrowDown') { ev.preventDefault(); items[(at + 1) % items.length].focus(); }
  else if (ev.key === 'ArrowUp') { ev.preventDefault(); items[(at - 1 + items.length) % items.length].focus(); }
  else if (ev.key === 'Home') { ev.preventDefault(); items[0].focus(); }
  else if (ev.key === 'End') { ev.preventDefault(); items[items.length - 1].focus(); }
  else if (ev.key === 'Tab') closeMenu(false);
});
function toggleLegend(on, refocus) {
  legend.hidden = !on; helpBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
  if (!on && refocus) helpBtn.focus({ preventScroll: true });
}
helpBtn.addEventListener('click', () => { closeMenu(false); toggleLegend(legend.hidden, false); });
document.addEventListener('click', ev => {   // a click anywhere else closes the menu and the legend
  if (!menu.hidden && !$('moreWrap').contains(ev.target)) closeMenu(false);
  if (!legend.hidden && ev.target !== helpBtn && !legend.contains(ev.target)) toggleLegend(false, false);
});
function isTyping(el) { return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable === true); }
function navOrder() { return order.filter(id => jobMatches(jobsById.get(id) || {})); }   // the jobs the keys number: those the filters show
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
    const el = document.activeElement;
    if (!menu.hidden) { closeMenu(true); return; }
    if (!legend.hidden) { toggleLegend(false, true); return; }
    if (openModal && krEscape(ev)) return;
    if (isTyping(el)) {   // Escape in a field clears or leaves the field; it must not close the panel
      if (el.id === 'fText' && el.value) { el.value = ''; filters.text = ''; applyFilters(); } else if (el.id === 'lSearch' && el.value) { el.value = ''; setLogQuery(''); } else el.blur();
      return;
    }
    if (krEscape(ev)) return;   // a zoomed camera: Escape zooms out first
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
/* ------------------------------------------------------------ modules (window.krOffice) */
// A module is a plain script office_static/m-NAME.js that calls krOffice.register({ name, init(api), drawBehind, drawFront }).
// Every call into a module is wrapped: a module that throws is reported once on the console and switched off alone.
const THEME = Object.freeze({
  name: 'night',
  ink: '#e8e0d0', muted: '#9d8fb0', paper: '#f4f6f8', paperInk: '#20242b',
  wall: '#5b4a68', wallDark: '#3a2c46', floor: '#c68b52', floorDark: '#8f5f33', carpet: '#7a2f3b', metal: '#3c434d', glass: '#9fd8ee',
  accent: '#ffd58a', good: '#3cb371', bad: '#d62839', warn: '#e6a23c', info: '#3d8bd9', blocked: '#e67e22', stale: '#8a8a92',
  signInk: '#ffe9b8', signPlate: '#1d1624',
  panel: '#231c29', panelEdge: '#3d3247', shadow: '#00000044',
  roles: Object.freeze(Object.assign({}, ROLE_COL)),
});
const PREF_PREFIX = 'kr-office-pref-';
const PREF_KEY = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const MODULE_NAME = /^[a-z][a-z0-9-]{0,31}$/;
const EVENT_NAMES = ['job:new', 'job:running', 'job:finished', 'job:failed', 'job:blocked', 'job:stale', 'job:resumed',
  'batch:new', 'batch:done', 'session:up', 'session:down', 'tick', 'pref'];
// The flags in the address (#off=a,b and #debug=rooms) are read once; writeHash keeps them.
const hashFlags = new URLSearchParams(location.hash.replace(/^#/, ''));
const flagList = k => new Set((hashFlags.get(k) || '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean));
const OFF_MODULES = flagList('off'), DEBUG_TOPICS = flagList('debug');
const clone = v => (v === undefined || v === null ? v : JSON.parse(JSON.stringify(v)));
const modules = [];                 // { name, def, state: 'new' | 'ok' | 'off' | 'error', error, api, ... }
const listeners = new Map();        // event name -> [{ mod, fn }]
const regions = [];                 // clickable regions, in the order they were added
const sceneItems = [];              // y-sorted items added by modules
let modulesBooted = false, hoverRegion = null, focusRegion = null, openModal = null;

function fail(mod, where, err) {
  if (mod.state === 'error') return;   // report once
  mod.state = 'error'; mod.error = String(err && err.message || err);
  try { console.error('kr office: module "' + mod.name + '" is switched off after an error in ' + where + ': ' + mod.error); } catch (e) { /* no console */ }
  releaseModule(mod);
}
function releaseModule(mod) {
  for (let i = regions.length - 1; i >= 0; i--) if (regions[i].mod === mod) dropRegion(regions[i]);
  for (let i = sceneItems.length - 1; i >= 0; i--) if (sceneItems[i].mod === mod) sceneItems.splice(i, 1);
  listeners.forEach((list, name) => { listeners.set(name, list.filter(l => l.mod !== mod)); });
  (mod.styles || []).forEach(s => { if (s.parentNode) s.parentNode.removeChild(s); }); mod.styles = [];
  if (openModal && openModal.mod === mod) openModal.close();
}
function guard(mod, where, fn) {   // runs fn for a module; true when it did not throw
  if (mod.state !== 'ok') return false;
  try { fn(); return true; } catch (e) { fail(mod, where, e); return false; }
}
function emit(name, payload) {
  const list = listeners.get(name);
  if (!list || !list.length) return;
  list.slice().forEach(l => { guard(l.mod, 'a "' + name + '" handler', () => l.fn(clone(payload))); });
}

/* data accessors (copies: a module cannot change what the page shows) */
function jobsCopy() { return Array.from(jobsById.values()).map(clone); }

/* events: a bus fed by diffing each poll */
let prevKeys2 = null, prevBatchDone = new Set(), prevBatches = new Set(), prevAlive = null, prevLimit = 0;
function batchInfo(list, name) {
  const mine = list.filter(j => j.batch === name);
  return { name, total: mine.length, done: mine.filter(j => j.state === 'finished').length,
    failed: mine.filter(j => j.state === 'finished' && j.exit_code !== 0).length, ids: mine.map(j => j.id) };
}
function diffJobs(list, askedFor) {
  const initial = prevKeys2 === null, backfill = !initial && askedFor !== prevLimit;   // "load older jobs" adds old jobs: not news
  const next = new Map(list.map(j => [j.id, stateKey(j)]));
  const old = prevKeys2 || new Map();
  list.forEach(j => {
    const k = next.get(j.id), was = old.get(j.id), quiet = initial || (backfill && was === undefined);
    if (was === undefined) {
      emit('job:new', { name: 'job:new', job: j, initial: quiet });
      if (j.resume_of) emit('job:resumed', { name: 'job:resumed', job: j, parent: jobsById.get(j.resume_of) || null, initial: quiet });
    }
    if (quiet || k === was) return;
    const ev = { name: '', job: j, prev: was || null, initial: false };
    if (k === 'running') emit('job:running', Object.assign(ev, { name: 'job:running' }));
    else if (k === 'blocked') emit('job:blocked', Object.assign(ev, { name: 'job:blocked' }));
    else if (k === 'done') emit('job:finished', Object.assign(ev, { name: 'job:finished' }));
    else if (k === 'failed') emit('job:failed', Object.assign(ev, { name: 'job:failed' }));
    else if (k === 'stale') emit('job:stale', Object.assign(ev, { name: 'job:stale' }));
  });
  const names = Array.from(new Set(list.filter(j => j.batch).map(j => j.batch)));
  names.forEach(name => {
    const b = batchInfo(list, name), last = list.filter(j => j.batch === name).sort((x, y) => (x.id < y.id ? -1 : 1)).pop();
    const complete = b.done === b.total;
    if (!prevBatches.has(name)) emit('batch:new', { name: 'batch:new', job: last, batch: b, initial });
    if (complete && !prevBatchDone.has(name) && !initial) emit('batch:done', { name: 'batch:done', job: last, batch: b, initial: false });
    if (complete) prevBatchDone.add(name); else prevBatchDone.delete(name);
    prevBatches.add(name);
  });
  prevKeys2 = next; prevLimit = askedFor;
}
function diffSessions(d) {
  const rows = d && Array.isArray(d.sessions) ? d.sessions.filter(s => s && typeof s.id === 'string') : [];
  const alive = new Map(rows.filter(s => s.probably_alive).map(s => [s.id, s]));
  const initial = prevAlive === null, was = prevAlive || new Map();
  alive.forEach((s, id) => { if (!was.has(id)) emit('session:up', { name: 'session:up', job: null, session: s, initial }); });
  was.forEach((s, id) => { if (!alive.has(id)) emit('session:down', { name: 'session:down', job: null, session: rows.find(r => r.id === id) || s, initial: false }); });
  prevAlive = alive;
}
function emitPoll(list, askedFor) {   // after a jobs poll has been applied: the events, then the tick
  try { diffJobs(list, askedFor); } catch (e) { console.error('kr office: the event diff failed: ' + (e && e.message)); }
  emitTick(true);
}
function emitTick(changed) {
  emit('tick', { name: 'tick', job: null, jobs: jobsCopy(), developer, session: clone(sessionInfo), now: Date.now(), initial: !tickSeen, changed });
  tickSeen = true;
}
let tickSeen = false;

/* preferences: small settings only, under one key prefix; storage that is blocked fails silently (the value then lives in memory) */
const prefMem = new Map();
function prefCheck(key) { if (typeof key !== 'string' || !PREF_KEY.test(key)) throw new TypeError('prefs: the key must match ' + PREF_KEY); }
const prefs = {
  get(key, fallback) {
    prefCheck(key);
    let raw = null;
    try { raw = localStorage.getItem(PREF_PREFIX + key); } catch (e) { /* blocked */ }
    if (raw !== null) { try { const v = JSON.parse(raw); if (v === null || ['string', 'number', 'boolean'].indexOf(typeof v) >= 0) return v; } catch (e) { /* not ours */ } }
    return prefMem.has(key) ? prefMem.get(key) : fallback;
  },
  set(key, value) {
    prefCheck(key);
    const t = typeof value;
    if (!(t === 'boolean' || (t === 'number' && isFinite(value)) || (t === 'string' && value.length <= 200))) throw new TypeError('prefs: only a boolean, a number or a string of at most 200 characters');
    prefMem.set(key, value);
    try { localStorage.setItem(PREF_PREFIX + key, JSON.stringify(value)); } catch (e) { /* blocked: the choice lasts for this page only */ }
    emit('pref', { name: 'pref', job: null, key, value });
  },
  remove(key) { prefCheck(key); prefMem.delete(key); try { localStorage.removeItem(PREF_PREFIX + key); } catch (e) { /* blocked */ } },
};

/* regions: clickable areas in logical coordinates, hit-tested before the characters, with a hidden button for the keyboard */
const regionBox = $('regions');
function dropRegion(r) {
  const i = regions.indexOf(r); if (i >= 0) regions.splice(i, 1);
  if (r.btn && r.btn.parentNode) r.btn.parentNode.removeChild(r.btn);
  if (hoverRegion === r) hoverRegion = null;
  if (focusRegion === r) focusRegion = null;
}
function hitRegion(p) {
  let best = null;
  regions.forEach(r => { if (p.x >= r.x && p.x < r.x + r.w && p.y >= r.y && p.y < r.y + r.h && (!best || r.z >= best.z)) best = r; });
  return best;
}
function fireRegion(r, how) {
  if (typeof r.onClick === 'function') guard(r.mod, 'the click of region "' + r.id + '"', () => r.onClick({ id: r.id, via: how, region: regionCopy(r) }));
}
function hoverTo(r) {
  if (r === hoverRegion) return;
  const was = hoverRegion; hoverRegion = r;
  if (was && typeof was.onHover === 'function') guard(was.mod, 'the hover of region "' + was.id + '"', () => was.onHover(false, regionCopy(was)));
  if (r && typeof r.onHover === 'function') guard(r.mod, 'the hover of region "' + r.id + '"', () => r.onHover(true, regionCopy(r)));
}
const regionCopy = r => ({ id: r.id, x: r.x, y: r.y, w: r.w, h: r.h, cursor: r.cursor, label: r.label });
function regionsFor(mod) {
  const mk = (spec) => {
    if (!spec || typeof spec.id !== 'string' || !spec.id) throw new TypeError('regions.add: an id is needed');
    if (regions.some(r => r.mod === mod && r.id === spec.id)) throw new Error('regions.add: the id "' + spec.id + '" is already used by this module');
    const r = { mod, id: spec.id, x: 0, y: 0, w: 0, h: 0, z: 0, cursor: 'pointer', label: '', onClick: null, onHover: null };
    const set = (s) => {
      ['x', 'y', 'w', 'h', 'z'].forEach(k => { if (s[k] !== undefined) { if (!isFinite(s[k])) throw new TypeError('regions: ' + k + ' must be a number'); r[k] = Number(s[k]); } });
      if (s.cursor !== undefined) r.cursor = String(s.cursor);
      if (s.label !== undefined) r.label = String(s.label).slice(0, 120);
      if (s.onClick !== undefined) r.onClick = s.onClick;
      if (s.onHover !== undefined) r.onHover = s.onHover;
    };
    set(spec);
    if (!(r.w > 0 && r.h > 0)) throw new TypeError('regions.add: w and h must be above 0');
    const btn = document.createElement('button');
    btn.type = 'button'; r.btn = btn;
    const text = () => { btn.textContent = r.label || r.id; btn.setAttribute('aria-label', r.label || r.id); };
    text();
    btn.addEventListener('click', ev => fireRegion(r, ev.detail === 0 ? 'keyboard' : 'mouse'));
    btn.addEventListener('focus', () => { focusRegion = r; hoverTo(r); });
    btn.addEventListener('blur', () => { if (focusRegion === r) focusRegion = null; if (hoverRegion === r) hoverTo(null); });
    regionBox.appendChild(btn);
    regions.push(r);
    return { id: r.id, remove() { dropRegion(r); }, update(patch) { set(patch || {}); text(); } };
  };
  return {
    add: mk,
    remove(id) { regions.filter(r => r.mod === mod && r.id === id).forEach(dropRegion); },
    list() { return regions.filter(r => r.mod === mod).map(regionCopy); },
  };
}
function drawRegionFocus() {   // a dashed outline on the region the mouse is over or the keyboard has reached
  const r = focusRegion || hoverRegion;
  if (!r) return;
  ctx.save(); ctx.strokeStyle = THEME.accent; ctx.lineWidth = 1.2; ctx.setLineDash([3, 2]);
  ctx.strokeRect(r.x + 0.5, r.y + 0.5, r.w - 1, r.h - 1); ctx.restore();
}

/* camera: a smooth zoom and pan of the whole world (canvas and boards) by a CSS transform, so toLogical keeps working
   (getBoundingClientRect includes the transform) */
const cam = { z: 1, tx: 0, ty: 0, rect: null, run: 0 };
function camApply() {
  const w = $('world'), st = $('stage');
  if (cam.z === 1 && cam.tx === 0 && cam.ty === 0 && !cam.rect) { w.style.transform = ''; st.classList.remove('zoomed'); return; }
  st.classList.add('zoomed');
  w.style.transform = 'translate(' + cam.tx.toFixed(2) + 'px,' + cam.ty.toFixed(2) + 'px) scale(' + cam.z.toFixed(4) + ')';
}
function camTarget(rect) {
  const st = $('stage'), cs = getComputedStyle(st), box = cv.getBoundingClientRect(), sr = st.getBoundingClientRect();
  const baseLeft = box.left - cam.tx, baseTop = box.top - cam.ty;   // where the world sits with no transform
  const s = (parseFloat(cv.style.width) || cv.width / DPR) / OW;   // CSS pixels per logical pixel (the bitmap may hold more pixels while zoomed)
  const padL = parseFloat(cs.paddingLeft) || 0, padT = parseFloat(cs.paddingTop) || 0;
  const vw = st.clientWidth - padL - (parseFloat(cs.paddingRight) || 0), vh = st.clientHeight - padT - (parseFloat(cs.paddingBottom) || 0);
  const x0 = Math.max(0, Math.min(OW - 1, rect.x)), y0 = Math.max(0, Math.min(H - 1, rect.y));
  const r = { x: x0, y: y0, w: Math.max(1, Math.min(OW - x0, rect.w)), h: Math.max(1, Math.min(H - y0, rect.h)) };
  const z = Math.max(0.25, Math.min(8, Math.min(vw / (r.w * s), vh / (r.h * s))));
  const cx = r.x + r.w / 2, cy = r.y + r.h / 2;
  return { z, tx: sr.left + padL + vw / 2 - baseLeft - cx * s * z, ty: sr.top + padT + vh / 2 - baseTop - cy * s * z, rect: r };
}
function camGo(target, ms) {   // target: { z, tx, ty, rect | null }; resolves true when it arrived, false when another move took over
  const id = ++cam.run, from = { z: cam.z, tx: cam.tx, ty: cam.ty }, t0 = performance.now();
  const tq = target.rect ? target.z : 1;   // the sharpness the view settles at
  if (tq > QZ) setZoomQuality(tq);   // zooming in: sharp from the first frame (one redraw); zooming out: after the move
  return new Promise(resolve => {
    cam.rect = target.rect;
    if (REDUCED || !(ms > 0)) { cam.z = target.z; cam.tx = target.tx; cam.ty = target.ty; if (!target.rect) cam.z = 1; camApply(); setZoomQuality(tq); resolve(true); return; }
    const step = now => {
      if (id !== cam.run) { resolve(false); return; }
      const k = Math.min(1, (now - t0) / ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      cam.z = from.z + (target.z - from.z) * e; cam.tx = from.tx + (target.tx - from.tx) * e; cam.ty = from.ty + (target.ty - from.ty) * e;
      if (k >= 1) { cam.z = target.z; cam.tx = target.tx; cam.ty = target.ty; }
      camApply();
      if (k < 1) requestAnimationFrame(step); else { setZoomQuality(tq); resolve(true); }
    };
    requestAnimationFrame(step);
  });
}
const camera = {
  zoomTo(rect, ms) {
    if (!rect || !['x', 'y', 'w', 'h'].every(k => isFinite(rect[k])) || !(rect.w > 0 && rect.h > 0)) throw new TypeError('camera.zoomTo: a rect { x, y, w, h } is needed');
    return camGo(camTarget(rect), ms === undefined ? 450 : ms);
  },
  reset(ms) {
    if (!cam.rect && cam.z === 1 && cam.tx === 0 && cam.ty === 0) return Promise.resolve(true);
    return camGo({ z: 1, tx: 0, ty: 0, rect: null }, ms === undefined ? 350 : ms);
  },
  zoomed() { return !!cam.rect; },
  state() { return { zoomed: !!cam.rect, z: cam.z, sharp: QZ, sc: SC, tx: cam.tx, ty: cam.ty, rect: cam.rect ? Object.assign({}, cam.rect) : null }; },
};
function camReapply() {   // the stage changed size (window, side panel): keep looking at the same rect
  if (!cam.rect) return;
  const t = camTarget(cam.rect); cam.z = t.z; cam.tx = t.tx; cam.ty = t.ty; cam.run++; camApply(); setZoomQuality(t.z);
}

/* panel: a modal dialog with a focus trap, built with DOM calls only */
const EL_TAGS = new Set(['div', 'span', 'p', 'h1', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'button', 'label', 'input', 'select', 'option', 'textarea',
  'pre', 'code', 'strong', 'em', 'small', 'b', 'i', 'br', 'hr', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'canvas', 'section', 'header', 'footer', 'nav', 'figure', 'figcaption', 'dl', 'dt', 'dd']);
const EL_ATTRS = new Set(['id', 'title', 'role', 'type', 'placeholder', 'value', 'for', 'tabindex', 'hidden', 'disabled', 'min', 'max', 'step',
  'maxlength', 'name', 'width', 'height', 'colspan', 'rowspan', 'checked', 'selected', 'readonly']);
function elFor(mod) {
  const add = (parent, kids) => {
    if (kids === null || kids === undefined || kids === false) return;
    if (Array.isArray(kids)) { kids.forEach(k => add(parent, k)); return; }
    if (typeof kids === 'string' || typeof kids === 'number') { parent.appendChild(document.createTextNode(String(kids))); return; }
    if (kids && kids.nodeType) { parent.appendChild(kids); return; }
    throw new TypeError('el: a child must be a string, a number or a node');
  };
  return function el(tag, props, children) {
    if (!EL_TAGS.has(tag)) throw new Error('el: the tag "' + tag + '" is not allowed');
    const e = document.createElement(tag);
    Object.keys(props || {}).forEach(k => {
      const v = props[k];
      if (v === null || v === undefined || v === false) return;
      if (k === 'text') e.textContent = String(v);
      else if (k === 'className' || k === 'class') e.className = String(v);
      else if (k === 'style' && typeof v === 'object') Object.keys(v).forEach(p => { e.style[p] = String(v[p]); });   // CSSOM: the page's CSP allows it
      else if (k === 'on' && typeof v === 'object') {
        Object.keys(v).forEach(n => {
          if (typeof v[n] !== 'function') throw new TypeError('el: on.' + n + ' must be a function');
          e.addEventListener(n, ev => { guard(mod, 'a "' + n + '" listener', () => v[n](ev)); });
        });
      } else if (EL_ATTRS.has(k) || /^(aria|data)-[a-z0-9-]+$/.test(k)) e.setAttribute(k, v === true ? '' : String(v));
      else throw new Error('el: the property "' + k + '" is not allowed (use text, never HTML)');
    });
    add(e, children);
    return e;
  };
}
const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';
let modalSeq = 0;
function panelFor(mod) {
  const el = elFor(mod);
  return {
    open(opts) {
      if (!opts || typeof opts.build !== 'function') throw new TypeError('panel.open: build(el) is needed');
      if (openModal) openModal.close();
      const opener = document.activeElement, tid = 'kro-title-' + (++modalSeq);
      const body = el('div', { className: 'kro-body' });
      const closeBtn = el('button', { type: 'button', text: 'close', 'aria-label': 'Close' });
      const box = el('div', { className: 'kro-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': tid, tabindex: '-1' },
        [el('div', { className: 'kro-head' }, [el('strong', { id: tid, text: String(opts.title || mod.name).slice(0, 120) }), closeBtn]), body]);
      const overlay = el('div', { className: 'kro-overlay' }, [box]);
      const inerted = [];
      Array.from(document.body.children).forEach(c => { if (c.tagName !== 'SCRIPT' && !c.inert) { c.inert = true; inerted.push(c); } });
      document.body.appendChild(overlay);
      let closed = false;
      const modal = { mod, close() {
        if (closed) return; closed = true;
        document.removeEventListener('focusin', keep, true);
        if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
        inerted.forEach(c => { c.inert = false; });
        if (openModal === modal) openModal = null;
        if (opener && opener.focus && document.contains(opener)) opener.focus();
        if (typeof opts.onClose === 'function') guard(mod, 'the onClose of a panel', () => opts.onClose());
      } };
      const focusables = () => Array.from(box.querySelectorAll(FOCUSABLE)).filter(n => !n.hidden);
      const keep = ev => { if (!overlay.contains(ev.target)) { const f = focusables(); (f[0] || box).focus(); } };
      document.addEventListener('focusin', keep, true);
      overlay.addEventListener('keydown', ev => {
        if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); modal.close(); return; }
        if (ev.key !== 'Tab') return;
        const f = focusables();
        if (!f.length) { ev.preventDefault(); box.focus(); return; }
        const first = f[0], last = f[f.length - 1], at = document.activeElement;
        if (ev.shiftKey && (at === first || at === box)) { ev.preventDefault(); last.focus(); }
        else if (!ev.shiftKey && at === last) { ev.preventDefault(); first.focus(); }
      });
      overlay.addEventListener('mousedown', ev => { if (ev.target === overlay) modal.close(); });
      closeBtn.addEventListener('click', () => modal.close());
      openModal = modal;
      if (!guard(mod, 'the build of a panel', () => opts.build(body))) { modal.close(); return null; }
      const f = focusables(); (f.find(n => n !== closeBtn) || f[0] || box).focus();
      return { close: modal.close, el: body, dialog: box };
    },
    close() { if (openModal && openModal.mod === mod) openModal.close(); },
    isOpen() { return !!openModal && openModal.mod === mod; },
  };
}
function krEscape(ev) {   // Escape: first the module panel, then the camera. True when it was used.
  if (openModal) { openModal.close(); return true; }
  if (cam.rect && !isTyping(document.activeElement)) { camera.reset(); return true; }
  return false;
}

/* the api of one module */
function makeApi(mod) {
  const demo = Object.freeze({
    active: DEMO,
    fixtures() { return DEMO && window.krDemo && window.krDemo.fixtures ? window.krDemo.fixtures() : []; },
    want(name) { return !!(DEMO && window.krDemo && window.krDemo.want && window.krDemo.want(String(name))); },
    step() { return !!(DEMO && window.krDemo && window.krDemo.step && window.krDemo.step()); },
    play(ms) { return !!(DEMO && window.krDemo && window.krDemo.play && window.krDemo.play(ms)); },
    stop() { if (DEMO && window.krDemo && window.krDemo.stop) window.krDemo.stop(); },
  });
  return Object.freeze({
    name: mod.name,
    world: Object.freeze({ w: OW, h: H, office: Object.freeze({ x: 0, y: 0, w: OW, h: H }) }),
    demo, theme: THEME, prefs, camera,
    boards: Object.freeze({   // the page's task and pull request data, for the wall boards (m-boards.js); the functions only read the job they get
      version: () => boardsVer, selected: () => selected, filters: () => Object.assign({}, filters), active: filterActive, clear: clearFilters,
      matches: j => jobMatches(j), bucket, counts: list => stateCounts(list), pin: j => pinState(j), link: boardLink, diff: j => diffText(j.result && j.result.diff), tests: j => testsText(j.tests),
    }),
    regions: regionsFor(mod),
    panel: panelFor(mod),
    el: elFor(mod),
    on(name, fn) {
      if (EVENT_NAMES.indexOf(name) < 0) throw new Error('on: unknown event "' + name + '" (known: ' + EVENT_NAMES.join(', ') + ')');
      if (typeof fn !== 'function') throw new TypeError('on: a function is needed');
      const l = { mod, fn }, list = listeners.get(name) || [];
      list.push(l); listeners.set(name, list);
      return () => { const cur = listeners.get(name) || []; listeners.set(name, cur.filter(x => x !== l)); };
    },
    scene: Object.freeze({
      add(item) {   // { y: number | () => number, draw(ctx, t, api) }: drawn among the desks and characters, sorted by y
        if (!item || typeof item.draw !== 'function' || !(typeof item.y === 'function' || isFinite(item.y))) throw new TypeError('scene.add: { y, draw } is needed');
        const rec = { mod, item };
        sceneItems.push(rec);
        return () => { const i = sceneItems.indexOf(rec); if (i >= 0) sceneItems.splice(i, 1); };
      },
    }),
    css(text) {
      if (typeof text !== 'string' || text.length > 50000) throw new TypeError('css: a string of at most 50000 characters');
      if (/@import/i.test(text)) throw new Error('css: @import is not allowed');
      const st = document.createElement('style');
      st.nonce = SCRIPT_NONCE;   // the page's style-src allows this nonce and nothing inline
      st.textContent = text; document.head.appendChild(st);
      (mod.styles = mod.styles || []).push(st);
      return st;
    },
    jobs: () => jobsCopy(),
    job: id => clone(jobsById.get(id)) || null,
    session: () => clone(sessionInfo),
    now: () => Date.now(),
    developer: () => developer,
    reduced: () => REDUCED,
    refresh() { forceFresh = true; pollJobs(); },
    openJob(id) { if (jobsById.has(id)) select(id); },
    flag: name => hashFlags.get(String(name)) || '',
    characters: () => Array.from(chars.values()).map(c => ({ id: c.id, x: c.x, y: c.y })),   // read-only: where each character stands now (for m-hover)
    desks: () => SLOTS.filter(s => s.desk).map(s => ({ pool: s.pool, x: s.x, y: s.y, w: s.w, job: s.occ || null })),   // read-only: the desks and the job id at each
    debug: topic => DEBUG_TOPICS.has(String(topic).toLowerCase()),
    rect: (x, y, w, h, c) => R(x, y, w, h, c),   // a rectangle snapped to device pixels, like the office draws its own
    text: (str, x, y, c, size, align) => T(String(str), x, y, c, size, align),
  });
}
const DEFAULT_OFF = new Set(['accountant']);   // the optional modules that start switched off
const moduleWanted = name => prefs.get('module-' + name, !DEFAULT_OFF.has(name)) !== false;
function runInit(mod) {
  if (mod.state !== 'new') return;
  if (OFF_MODULES.has(mod.name) || !moduleWanted(mod.name)) { mod.state = 'off'; return; }   // the settings dialog sets module-NAME
  mod.state = 'ok';
  mod.api = makeApi(mod);
  guard(mod, 'init', () => { if (typeof mod.def.init === 'function') mod.def.init(mod.api); });
}
window.krOffice = Object.freeze({
  version: 1,
  register(def) {
    if (!def || typeof def.name !== 'string' || !MODULE_NAME.test(def.name)) { console.error('kr office: register needs a name like "my-module"'); return false; }
    if (modules.some(m => m.name === def.name)) { console.error('kr office: the module "' + def.name + '" is already registered'); return false; }
    const mod = { name: def.name, def, state: 'new', error: null, styles: [] };
    modules.push(mod);
    if (modulesBooted) runInit(mod);   // a script that loads after the first poll started
    return true;
  },
  modules() { return modules.map(m => ({ name: m.name, state: m.state, error: m.error })); },
  api(name) { const m = modules.find(x => x.name === name); return m && m.state === 'ok' ? m.api : null; },   // for tests and debugging
});
/* ------------------------------------------------------------ settings: a high contrast look and one switch per optional module */
const OPTIONAL = [['accountant', 'Accountant: estimated cost (off by default)'], ['report', 'Daily report'], ['blueprint', 'Flow blueprint'], ['triage', 'Failure triage board']];
const applyContrast = () => document.documentElement.classList.toggle('kr-contrast', prefs.get('contrast', false) === true);
applyContrast();
function openSettings() {
  const core = { name: 'settings', state: 'ok', def: {}, styles: [] };
  const el = elFor(core);
  panelFor(core).open({ title: 'Office settings', build(body) {
    const reload = el('button', { type: 'button', text: 'Reload the page', hidden: true, on: { click: () => location.reload() } });
    const check = (text, checked, onChange, disabled) => {
      const box = el('input', { type: 'checkbox', disabled: !!disabled, on: { change: ev => onChange(ev.target.checked) } });
      box.checked = checked;
      return el('label', { style: { display: 'flex', gap: '8px', alignItems: 'center', padding: '2px 0' } }, [box, el('span', { text })]);
    };
    body.appendChild(el('h3', { text: 'Look' }));
    body.appendChild(check('High contrast', prefs.get('contrast', false) === true, on => { prefs.set('contrast', on); applyContrast(); }));
    if (REDUCED) body.appendChild(el('p', { text: 'Your system asks for reduced motion: the office is drawn still.' }));
    body.appendChild(el('h3', { text: 'Optional modules' }));
    OPTIONAL.forEach(o => {
      const m = modules.find(x => x.name === o[0]);
      const byFlag = OFF_MODULES.has(o[0]), errored = !!m && m.state === 'error';
      body.appendChild(check(o[1] + (errored ? ' (switched off after an error)' : byFlag ? ' (off by #off= in the address)' : ''),
        !errored && !byFlag && moduleWanted(o[0]), on => { prefs.set('module-' + o[0], on); reload.hidden = false; }, byFlag || errored));
      if (m && m.state === 'ok' && typeof m.def.open === 'function') {
        body.appendChild(el('button', { type: 'button', text: 'Open: ' + o[0], on: { click: () => { guard(m, 'open', () => m.def.open()); } } }));
      }
    });
    body.appendChild(el('p', { text: 'A module change applies after a reload.' }));
    body.appendChild(reload);
  } });
}
$('bSettings').addEventListener('click', openSettings);
function initModules() { modulesBooted = true; modules.slice().forEach(runInit); }
function runLayer(kind, t) {
  modules.forEach(m => {
    if (m.state !== 'ok' || typeof m.def[kind] !== 'function') return;
    ctx.save();
    try { guard(m, kind, () => m.def[kind](ctx, t, m.api)); } finally { ctx.restore(); }
  });
}
function drawSceneItem(rec, t) {
  ctx.save();
  try { guard(rec.mod, 'a scene item', () => rec.item.draw(ctx, t, rec.mod.api)); } finally { ctx.restore(); }
}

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
function boot() {   // after every script of the page has run, so every module is registered before the loop and the first poll start
  const go = () => { initModules(); start(); };
  if (DEMO) {   // the demo data is a separate file that only ?demo=1 loads; the page's script nonce lets it run
    const demo = document.createElement('script');
    demo.src = '/static/demo.js'; demo.nonce = SCRIPT_NONCE;
    demo.onload = go;
    demo.onerror = () => { apiError = 'demo data failed to load'; go(); };
    document.head.appendChild(demo);
  } else go();
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else Promise.resolve().then(boot);
if (window.__krTest) window.__krTest({ api, copy, jobMatches, filters, notifyChanges, setNotify, say });   // test hook: a no-op in the browser
})();
