'use strict';
(function () {
const SCRIPT_NONCE = (document.currentScript && document.currentScript.nonce) || '';
const OW = 800, H = 390;   // the whole world is the office: 800 x 390 logical pixels (a 40 px back wall, then the rooms)
let SC = 2, DPR = 1;
const params = new URLSearchParams(location.search);
// The server writes the token into this meta tag when it serves "/", so a cookie-only reload works too.
const metaToken = (document.querySelector('meta[name="ns-token"]') || {}).content || '';
const TOKEN = metaToken.startsWith('__NS_') ? '' : metaToken;
if (params.has('token')) {
  params.delete('token');
  const rest = params.toString();
  history.replaceState(null, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
}
const DEMO = params.get('demo') === '1';
if (DEMO) document.title = 'Nightshift office (DEMO data)';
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
let authLost = false;   // a 403: stop polling
const LINK_GONE = 'This link is not valid any more. Run `ns office` again and use the new link.';
function api(path, etag) {   // etag: the last ETag of this path; an unchanged reply (304) resolves to null
  if (DEMO) return window.nsDemo.api(path);
  const headers = { 'X-Ns-Token': TOKEN };
  if (etag) headers['If-None-Match'] = etag;
  return fetch(path, { headers, cache: 'no-store', signal: AbortSignal.timeout(20000) }).then(r => {
    if (r.status === 304) return null;
    if (r.status === 403) { authLost = true; throw new Error(LINK_GONE); }   // the server was restarted or the link is wrong: polling again cannot help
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
const EXIT_LONG = { 0: 'finished', 1: 'the agent or the command returned an error', 2: 'ns-remote could not run it (see the log)', 3: 'no API key for the engine (for kiro, run ns keys)',
  4: 'workspace gone, guard agent missing or GitHub token problem', 5: 'commits were not pushed to your fork', 6: 'the guard did not start',
  124: 'the time limit was reached', 130: 'interrupted', 137: 'killed', 143: 'cancelled or stopped (SIGTERM)' };
// An exec job's exit code is its command's own code: only the time limit, cancel and signal codes come from ns-remote.
const EXEC_NS_CODES = new Set([124, 130, 137, 143]);
const nsMeaning = (code, mode) => mode !== 'exec' || EXEC_NS_CODES.has(code);
function exitShort(code, mode) { return code === null || code === undefined ? '' : !nsMeaning(code, mode) ? 'exit ' + code : (EXIT_SHORT[code] || (code > 128 && code < 160 ? 'signal ' + (code - 128) : '')); }
function exitLong(code, mode) { return code === null || code === undefined ? '' : !nsMeaning(code, mode) ? (code === 0 ? 'finished' : 'the command exited with ' + code) : (EXIT_LONG[code] || (code > 128 && code < 160 ? 'got signal ' + (code - 128) : 'the agent or command exited with ' + code)); }
// What to do next for a failed job (docs/troubleshooting.md, "Job exit codes"). Plain text, no links.
const EXIT_NEXT = { 1: 'read the end of the log (ns logs); the agent or the command failed', 2: 'the error: line in ns logs says why ns-remote could not run it',
  3: 'run ns keys, then ns doctor', 4: 'ns logs tells the cause: a gone workspace (start a new ns run), a missing ns-guard agent (ns admin build-image, ns upgrade) or the GitHub token (ns keys, ns doctor)',
  5: 'the work is not on your fork: ns resume this job and ask the agent to push, or ns fetch it; see the saved work row', 6: 'run.sh refused to start the guard: see the [guard] ERROR line in ns logs; ns admin build-image, ns upgrade',
  124: 'the time limit was reached: split the task, or ns resume and continue' };
function exitNext(code, mode) { return code === null || code === undefined || code === 0 ? '' : !nsMeaning(code, mode) ? 'read the end of the log (ns logs); the command failed' : (EXIT_NEXT[code] || (code > 128 && code < 160 ? 'the job got signal ' + (code - 128) + '; ns logs shows the end of the log' : '')); }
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

/* ------------------------------------------------------------ places
   Where a job stands says what state it is in:
     running   a desk in its role room (desks are generated: one only exists while a running job sits at it)
     done      a labelled box on the DONE shelf on the back wall (id, run time, a link mark when it has a branch or PR)
     failed    the red HELP DESK corner, waiting with its short reason
     blocked   in line at the GUARD desk, amber glow
     stale     asleep at a dim NIGHT DESK with a STALE sign
   A job that changes state walks to its new place (it jumps there under reduced motion) and takes the first free spot there.
   Nobody else moves, and nobody moves while a job panel is open (the move waits until the panel closes). */
const SLOTS = [];   // every spot of every place; a desk is only drawn while a job sits at it
function addSlot(pool, x, y, w, desk, h) { SLOTS.push({ pool, x, y, w, h: h || 0, desk: desk !== false, occ: null }); }
addSlot('ceo', 88, 118, 70);
for (let i = 0; i < 7; i++) addSlot('board', 214 + i * 38, 106, 38);
const DESK_ROWS = [222, 267, 312], DESK_OVERLAY = { top: 9, bottom: 32 };
// Desk rows are 45 px apart. A desk overlay (plate, status icon, interns) sits side by side in the band
// DESK_OVERLAY.top..bottom below the slot's y, so it must stay shorter than that pitch.
DESK_ROWS.forEach(y => [58, 160, 262, 364].forEach(x => addSlot('dev', x, y, 40)));
DESK_ROWS.slice(0, 2).forEach(y => [456, 508].forEach(x => addSlot('research', x, y, 44)));
[546, 628, 710].forEach(x => addSlot('qa', x, 122, 54));
[614, 666, 718, 770].forEach(x => addSlot('ops', x, 356, 48));
const NIGHT_Y = 352;
[109, 211, 313, 415].forEach(x => addSlot('stale', x, NIGHT_Y, 36));   // between the columns of the dev desks: nobody stands behind a plate
[230, 258, 286].forEach(y => [610, 676, 742].forEach(x => addSlot('help', x, y, 0, false)));   // the id and the reason stand to the right of each head
[334, 357, 380].forEach(y => [486, 540].forEach(x => addSlot('guard', x, y, 0, false)));   // two columns: the ids stand to the right of each head
const SHELF = { x0: 44, pitch: 32, per: 23, tiers: [3, 21], bw: 30, bh: 17 };   // two tiers of boxes on the back wall
SHELF.tiers.forEach(ty => { for (let i = 0; i < SHELF.per; i++) addSlot('shelf', SHELF.x0 + i * SHELF.pitch + SHELF.bw / 2, ty + SHELF.bh / 2, SHELF.bw, false, SHELF.bh); });
const DOOR = { x: 560, y: 388 };
const ROOMS = {   // the zones of the floor: [x, y, w, h]; a room with nobody in it is dimmed
  ceo: [0, 40, 170, 140], board: [172, 40, 308, 140], qa: [480, 40, 320, 140], dev: [0, 182, 430, 156],
  research: [432, 182, 98, 108], stale: [0, 338, 468, 52], help: [590, 180, 210, 116], ops: [590, 296, 210, 94], guard: [470, 292, 116, 98],
};
const PLACE_POOL = { shelf: 'shelf', help: 'help', guard: 'guard', stale: 'stale' };
function placeOf(j) {
  const k = stateKey(j);
  return k === 'done' ? 'shelf' : k === 'failed' ? 'help' : k === 'blocked' ? 'guard' : k === 'stale' ? 'stale' : 'desk';
}
function claimSlot(place, role) {   // the first free spot in order (jobs are claimed in start order, so the layout is the same after a reload)
  const pools = place === 'desk' ? [role, 'dev', 'research', 'ops', 'qa', 'board'] : [PLACE_POOL[place]];
  for (const pool of pools) {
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
let overflow = {};            // place -> how many jobs found no free spot there (the places show "+N")
const WALK_PX_S = 90, WALK_MAX_S = 1.4;   // a walk is short: at most about a second and a half, however far the new place is

function setTarget(c, slot) {   // walk to the spot (a shelf box: walk to the wall below it, the box appears on arrival)
  c.slot = slot; slot.occ = c.id; c.boxed = false;
  c.tx = slot.x; c.ty = slot.y;
  if (slot.h) { c.tx = slot.x; c.ty = 46; }
  if (REDUCED) settle(c);
}
function settle(c) {   // arrived (or instant move): a box sits on its shelf, everyone else stands at the spot
  c.x = c.tx; c.y = c.ty; c.walking = false;
  if (c.slot && c.slot.h) { c.boxed = true; c.x = c.slot.x; c.y = c.slot.y; }
}
function sync(jobs) {
  jobsById.clear(); jobs.forEach(j => jobsById.set(j.id, j));
  const seen = new Set(jobs.map(j => j.id));
  left.forEach(id => { if (!seen.has(id)) left.delete(id); });   // only the ids still listed need remembering
  const now = performance.now();
  chars.forEach(c => {
    const job = jobsById.get(c.id);
    if (job) { c.job = job; if (job.state === 'finished' && !c.fin) c.fin = now; }
  });
  chars.forEach(c => { if (!seen.has(c.id)) leave(c); });
  reconcile();
  firstSync = false;
}
/* Puts every job at the place of its state. A job that changed state walks to the first free spot of its new place, a job
   with no character yet takes one; nobody else moves. While a panel is open nobody moves at all (jobs that arrive may still walk in). */
function reconcile() {
  const list = Array.from(jobsById.values()).sort((a, b) => (a.id < b.id ? -1 : 1));
  list.forEach(job => {
    const pl = placeOf(job), role = normRole(job.role);
    let c = chars.get(job.id);
    if (!c) {
      if (left.has(job.id)) return;
      const slot = claimSlot(pl, role);
      if (!slot) return;
      const L = look(job.id), fromDoor = !firstSync && !REDUCED && (pl === 'desk' || pl === 'guard');
      c = { id: job.id, job, L, slot: null, place: pl, x: fromDoor ? DOOR.x : slot.x, y: fromDoor ? DOOR.y : slot.y, tx: 0, ty: 0,
            walking: false, leaving: false, boxed: false, fin: job.state === 'finished' ? performance.now() : 0, ph: (L.h % 628) / 100 };
      chars.set(job.id, c);
      setTarget(c, slot);
      if (!fromDoor) settle(c);
    } else if (c.leaving) {
      if (job.state !== 'finished') {   // the job came back (a partial listing): bring it back to a spot
        const slot = claimSlot(pl, role);
        if (slot) { c.leaving = false; c.place = pl; setTarget(c, slot); }
      }
    } else if (c.place !== pl && !selected) {   // the state changed: walk to the new place (not while a panel is open)
      const slot = claimSlot(pl, role);
      if (c.slot) c.slot.occ = null;
      c.slot = null;
      if (slot) { c.place = pl; c.fin = job.state === 'finished' ? (c.fin || performance.now()) : 0; setTarget(c, slot); }
      else chars.delete(c.id);
    }
  });
  overflow = {};
  jobsById.forEach(j => { if (!chars.has(j.id) && !left.has(j.id)) { const pl = placeOf(j); overflow[pl] = (overflow[pl] || 0) + 1; } });
  order = list.map(j => j.id).filter(id => chars.has(id));
}
let order = [];
function leave(c) {
  if (c.leaving) return;
  c.leaving = true;
  if (c.slot) { c.slot.occ = null; c.slot = null; }
  c.tx = DOOR.x; c.ty = DOOR.y + 6;
  if (REDUCED || c.boxed) { chars.delete(c.id); left.add(c.id); }   // a box is just taken off the shelf
}
function updateChars(dt) {
  const now = performance.now();
  chars.forEach(c => {
    if (!c.leaving && c.fin && now - c.fin > TTL * 1000) leave(c);
    if (c.boxed) return;
    const dx = c.tx - c.x, dy = c.ty - c.y, d = Math.hypot(dx, dy);
    if (d > 1) {
      const st = Math.min(d, Math.max(WALK_PX_S, d / WALK_MAX_S) * dt);
      c.x += dx / d * st; c.y += dy / d * st; c.walking = true;
    } else { settle(c); if (c.leaving) { chars.delete(c.id); left.add(c.id); } }
  });
}

/* ------------------------------------------------------------ background */
const bg = document.createElement('canvas');
const PLANTS = [[176, 172], [8, 172], [474, 172], [584, 176], [466, 346], [794, 384]];   // the gardener waters these when there is no job
const SIGNS = [];   // the room signs painted on the background: { room, str, x, y, size, align, rect } (rect: where the plate is)
function roomSign(room, str, x, y, size, align) {   // a room sign; the plate is kept for the "needs a look" badge, the lit sign of an empty room and the label list
  const w = (setFont(g, size), Math.ceil(g.measureText(str).width) + 4), h = Math.ceil(size) + 3, x0 = align === 'left' ? x - 2 : x - w / 2;
  SIGNS.push({ room, str, x, y, size, align, rect: { x: x0, y: y - h / 2, w, h } });
  sign(str, x, y, size, align);
}
function paintBackground() {
  const b = bg.getContext('2d');
  g = b; gray = false;
  b.setTransform(SC, 0, 0, SC, 0, 0);
  b.clearRect(0, 0, OW, H);
  SIGNS.length = 0;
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
  // the back wall is the DONE shelf: two planks; the boxes of finished jobs are drawn on them (drawShelf)
  rc(0, 0, OW, 40, '#5b4a68');
  for (let x = 0; x < OW; x += 16) rc(x, 0, 1, 40, '#00000014');
  SHELF.tiers.forEach(ty => { rc(40, ty + SHELF.bh, SHELF.per * SHELF.pitch + 6, 2, '#6b4a30'); rc(40, ty + SHELF.bh, SHELF.per * SHELF.pitch + 6, 1, '#8a6240'); });
  rc(0, 37, OW, 3, '#3a2c46'); rc(0, 36, OW, 1, '#7a6a8a');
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
  rc(0, 182, 530, 3, '#00000020');
  // help desk carpet (the red corner)
  rc(590, 180, 210, 116, '#5a2028'); for (let y = 180; y < 296; y += 4) rc(590, y, 210, 1, '#00000018');
  rc(596, 204, 198, 86, '#6a2832'); for (let x = 596; x < 794; x += 52) rc(x, 204, 1, 86, '#00000020');
  for (let x = 590; x < 800; x += 14) { rc(x, 180, 7, 3, '#e8c22a'); rc(x + 7, 180, 7, 3, '#222'); }   // hazard stripe
  rc(596, 184, 104, 15, '#4b2e1a'); rc(596, 184, 104, 3, '#7a4a2c'); rc(600, 188, 22, 8, '#111'); rc(602, 189, 18, 6, '#2a0f12');   // the counter
  // research nook: a reading room (light floor, a rug and a bookcase), never a dark hole
  rc(432, 184, 98, 106, '#5f8f6f'); for (let y = 184; y < 290; y += 4) rc(432, y, 98, 1, '#00000012');
  rc(440, 200, 82, 84, '#6aa07f'); rc(443, 203, 76, 78, '#79b08c');
  rc(434, 184, 94, 10, '#4b2e1a'); rc(435, 185, 92, 8, '#2e1b0f');
  for (let k = 0; k < 22; k++) rc(436 + k * 4.2, 186 + (k % 3 === 0 ? 0 : 1), 3.2, k % 3 === 0 ? 7 : 6, hsl(hashStr('rb' + k) % 360, 50, 48));
  // night desks: the dim row at the foot of the dev floor
  rc(0, 338, 468, 52, '#343a52'); for (let y = 338; y < 386; y += 8) rc(0, y, 468, 1, '#00000030');
  rc(0, 338, 468, 2, '#1c2034');
  b.fillStyle = '#e8d98a'; b.beginPath(); b.arc(448, 352, 6, 0, Math.PI * 2); b.fill(); b.fillStyle = '#343a52'; b.beginPath(); b.arc(451, 350, 5.2, 0, Math.PI * 2); b.fill();   // a moon
  rc(8, 343, 76, 22, '#1c2034'); rc(9, 344, 74, 20, '#4a5072');   // the STALE sign
  // ops floor
  rc(590, 296, 210, 94, '#3c434d'); for (let y = 296; y < H; y += 8) rc(590, y, 210, 1, '#2d333b'); for (let x = 590; x < 800; x += 8) rc(x, 296, 1, 94, '#2d333b');
  // the guard post: a rug with an amber hazard stripe, the guard desk and the queue
  rc(470, 292, 116, 98, '#5a4030'); rc(473, 296, 110, 91, '#6e4e38');
  for (let x = 470; x < 586; x += 12) { rc(x, 292, 6, 4, '#e8a43a'); rc(x + 6, 292, 6, 4, '#2a2230'); }
  rc(472, 296, 112, 14, '#3a2c46'); rc(472, 296, 112, 2, '#6a5a7a'); rc(472, 308, 112, 2, '#241a2e');
  rc(476, 298, 10, 8, '#111'); rc(477, 299, 8, 6, '#2a2a10');
  // lobby door
  rc(536, 386, 48, 4, '#2a2230'); rc(540, 388, 40, 2, '#5a3a2a');
  // dividers (low walls with gaps)
  rc(168, 40, 4, 90, '#3a2c46'); rc(168, 160, 4, 20, '#3a2c46');
  rc(478, 40, 4, 60, '#3a2c46'); rc(478, 132, 4, 48, '#3a2c46');
  rc(586, 180, 4, 90, '#3a2c46'); rc(586, 296, 4, 94, '#3a2c46');
  rc(590, 296, 80, 4, '#3a2c46'); rc(700, 296, 100, 4, '#3a2c46');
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
  // QA lab back wall: the pull request corkboard (m-boards.js) hangs at x 536..714, y 44..90; the test screen is at x 720..794 (drawQaScreen)
  // plants
  PLANTS.forEach(p => {
    rc(p[0] - 4, p[1] - 3, 8, 7, '#a0522d'); rc(p[0] - 5, p[1] - 4, 10, 2, '#b8693a');
    rc(p[0] - 5, p[1] - 12, 4, 9, '#2e8b3a'); rc(p[0] + 1, p[1] - 12, 4, 9, '#3aa04a'); rc(p[0] - 2, p[1] - 15, 4, 10, '#46b857');
  });
  // server racks, all dark: one rack lights per running AgentCore session (drawRacks)
  for (let i = 0; i < 7; i++) { const x = 604 + i * 27; rc(x, 302, 22, 28, '#1d2127'); rc(x + 1, 303, 20, 26, '#2b3139'); for (let u = 0; u < 5; u++) rc(x + 2, 304 + u * 5, 18, 4, '#3a424d'); }
  // room signs
  roomSign('ceo', 'CEO CORNER OFFICE', 88, 78, 6);
  roomSign('board', 'BOARDROOM', 178, 51, 6, 'left');
  roomSign('qa', 'QA LAB', 762, 104, 6);
  roomSign('dev', 'DEV OPEN SPACE', 160, 191, 6);
  roomSign('research', 'RESEARCH', 469, 191, 6);
  roomSign('help', 'HELP DESK (FAILED)', 746, 191, 6);
  roomSign('guard', 'GUARD (BLOCKED)', 514, 303, 6);
  roomSign('ops', 'OPS + SESSION RACKS', 696, 299, 6);
  SIGNS.push({ room: 'stale', str: 'STALE', rect: { x: 8, y: 343, w: 76, h: 22 }, fixed: true });
  T('STALE', 46, 350.5, '#f2ead8', 8); T('probably stopped', 46, 359, '#d4d8ee', 6);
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
    R(x + 7, y - 11, 11, 9, '#222'); R(x + 8, y - 10, 9, 7, c && c.job.state === 'stale' ? '#1a1d24' : c ? (on ? '#9ef' : '#5bd') : '#223');
    if (c && c.job.state !== 'stale') R(x + 9, y - 8 + (on ? 1 : 0), 5, 1, '#fff');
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
  const slump = c.job.state === 'stale';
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
  // head (a stale job is slumped: the head hangs lower and a little to the side, the eyes are shut)
  const hx = slump ? 2 : 0, hy = dy + (slump ? 3 : 0);
  R(x - 4 + hx, y - 20 + hy, 8, 8, L.skin);
  const hairOn = role !== 'ops';
  if (hairOn) { R(x - 4 + hx, y - 21 + hy, 8, 3, L.hair); R(x - 5 + hx, y - 20 + hy, 1, 5, L.hair); R(x + 4 + hx, y - 20 + hy, 1, 5, L.hair); }
  // eyes
  if (blink || slump) { R(x - 3 + hx, y - 16 + hy, 2, 1, '#222'); R(x + 1 + hx, y - 16 + hy, 2, 1, '#222'); }
  else { R(x - 3 + hx, y - 17 + hy, 2, 2, '#111'); R(x + 1 + hx, y - 17 + hy, 2, 2, '#111'); }
  R(x - 1 + hx, y - 13 + hy, 2, 1, '#a0524a');
  // role head gear
  if (role === 'dev') { R(x - 5 + hx, y - 23 + hy, 10, 2, '#222'); R(x - 6 + hx, y - 19 + hy, 2, 5, hsl(L.hue2, 70, 55)); R(x + 4 + hx, y - 19 + hy, 2, 5, hsl(L.hue2, 70, 55)); }
  if (role === 'research') { R(x - 4 + hx, y - 18 + hy, 3, 3, '#222'); R(x + 1 + hx, y - 18 + hy, 3, 3, '#222'); R(x - 3 + hx, y - 17 + hy, 1, 1, '#cfe8ff'); R(x + 2 + hx, y - 17 + hy, 1, 1, '#cfe8ff'); R(x - 1 + hx, y - 17 + hy, 2, 1, '#222'); }
  if (role === 'ops') { R(x - 5 + hx, y - 24 + hy, 10, 5, '#ffcc1a'); R(x - 6 + hx, y - 20 + hy, 12, 1, '#e0a800'); R(x - 1 + hx, y - 25 + hy, 2, 2, '#ffe066'); }
  if (role === 'ceo') { R(x - 4 + hx, y - 21 + hy, 8, 2, L.hair); }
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

function drawIndicators(c, t, dx, atTop) {   // dx and atTop move the icons beside a desk plate
  const job = c.job, act = job.activity, x = Math.round(c.x) + (dx || 0), y = Math.round(c.y);
  const top = atTop === undefined ? y - 30 : atTop;
  if (act === 'thinking' && job.state !== 'finished') {
    R(x + 5, top - 4, 17, 8, '#fff'); R(x + 3, top + 4, 2, 2, '#fff');
    const n = REDUCED ? 3 : (Math.floor(t * 2.5) % 4);
    for (let i = 0; i < 3; i++) R(x + 8 + i * 5, top - 1 + (i === n - 1 && !REDUCED ? -1 : 0), 2, 2, i < n ? '#444' : '#ccc');
    LABELS.push({ x: x + 2, y: top - 5, w: 21, h: 12, kind: 'icon' });
  } else if (act === 'blocked') {   // a running job that was blocked while a panel froze the office: it walks to the guard later
    const p = !REDUCED && Math.floor(t * 3) % 2;
    T('!', x - 9, top + (p ? -1 : 0), '#e02020', 11);
    const cx = x + 13, cy = top + 1;
    ctx.fillStyle = '#d62020'; ctx.beginPath();
    for (let i = 0; i < 8; i++) { const a = Math.PI / 8 + i * Math.PI / 4; ctx.lineTo(cx + Math.cos(a) * 6, cy + Math.sin(a) * 6); }
    ctx.closePath(); ctx.fill(); ctx.strokeStyle = '#fff'; ctx.lineWidth = 0.6; ctx.stroke();
    R(cx - 3, cy - 1, 6, 2, '#fff');
    LABELS.push({ x: x - 14, y: top - 8, w: 34, h: 16, kind: 'icon' });
  } else if (act === 'done') {
    ctx.strokeStyle = '#1fbf4a'; ctx.lineWidth = 2; ctx.lineCap = 'square'; ctx.beginPath();
    ctx.moveTo(x + 6, top + 2); ctx.lineTo(x + 9, top + 5); ctx.lineTo(x + 15, top - 3); ctx.stroke();
    LABELS.push({ x: x + 4, y: top - 5, w: 13, h: 12, kind: 'icon' });
  } else if (act === 'failed') {
    const cl = '#8a909a';
    R(x - 8, top - 4, 16, 6, cl); R(x - 5, top - 7, 9, 4, cl); R(x + 2, top - 6, 7, 4, '#9aa0aa');
    for (let i = 0; i < 4; i++) { const f = REDUCED ? i * 2 : (t * 14 + i * 5) % 9; R(x - 6 + i * 4, top + 3 + f, 1, 3, '#6aa8e0'); }
    LABELS.push({ x: x - 8, y: top - 7, w: 17, h: 22, kind: 'icon' });
  }
}

const ROLE_LETTER = { ceo: 'C', board: 'B', dev: 'D', qa: 'Q', research: 'R', ops: 'O' };
const BADGE_COL = '#6d6684';   // the role badge is neutral on purpose: a state colour on it (a blue D on a failed job) would read as a state
function drawBox(c, t) {   // a finished job: a cardboard box on the DONE shelf: role badge, id, run time and a link mark when it has a branch or PR
  const sl = c.slot, x = sl.x - sl.w / 2, y = sl.y - sl.h / 2, job = c.job, lk = job.links && (job.links.pr || job.links.compare);
  const dim = filterActive() && !jobMatches(job);
  ctx.save(); ctx.globalAlpha = dim ? 0.25 : 1;
  R(x, y, sl.w, sl.h, '#b98a52'); R(x, y, sl.w, 2, '#d9ab70'); R(x + sl.w / 2 - 1, y, 2, 2, '#e8d3a8');
  R(x + 1, y + 2, sl.w - 2, sl.h - 3, '#f6eccd'); R(x, y + sl.h - 1, sl.w, 1, '#7a5a34');
  R(x + 2, y + 3, 7, 7, BADGE_COL); T(ROLE_LETTER[normRole(job.role)], x + 5.5, y + 6.9, '#fff', 6);
  T(String(job.short).slice(0, 4), x + 10 + (sl.w - 11) / 2, y + 6.4, '#2a2014', 8);
  T(fmtDur(job.elapsed), x + sl.w / 2, y + 13.2, '#2d5a3d', 6);
  if (lk) {   // a chain on the lid: this job has a branch or a pull request
    R(x + sl.w - 14, y - 1, 13, 5, '#2a6fc9');
    R(x + sl.w - 12, y, 5, 3, '#fff'); R(x + sl.w - 11, y + 1, 3, 1, '#2a6fc9'); R(x + sl.w - 8, y, 5, 3, '#fff'); R(x + sl.w - 7, y + 1, 3, 1, '#2a6fc9'); R(x + sl.w - 8, y + 1, 2, 1, '#fff');
  }
  if (selected === c.id) { ctx.strokeStyle = '#ffd58a'; ctx.lineWidth = 1; ctx.strokeRect(x - 1.5, y - 1.5, sl.w + 3, sl.h + 3); }
  ctx.restore();
}
function drawChar(c, t) {
  if (c.boxed) { drawBox(c, t); return; }
  const seated = !!(c.slot && c.slot.desk && !c.walking);
  if (seated) drawChair(c.slot.x, c.slot.y);
  ctx.save();
  gray = c.job.state === 'stale';
  ctx.globalAlpha = (gray ? 0.85 : 1) * (filterActive() && !jobMatches(c.job) ? 0.25 : 1);   // characters the filter hides fade out
  drawPerson(c, t, seated);
  gray = false;
  ctx.restore();
  c.drawnSeated = seated;
}

const labelWidths = new Map();   // font size + label text -> width of its box
function labelW(label, size) {
  const key = size + label;
  let w = labelWidths.get(key);   // the width only depends on the text
  if (w === undefined) {
    if (labelWidths.size >= 500) labelWidths.clear();
    setFont(ctx, size);
    w = Math.ceil(ctx.measureText(label).width) + 6; labelWidths.set(key, w);
  }
  return w;
}
function reasonWord(j) { const c = j.exit_code; return (c === null || c === undefined ? 'failed' : (exitShort(c, j.mode) || 'exit ' + c)).slice(0, 12); }
const LABELS = [];   // the plates, icons and interns drawn in this frame: [{ x, y, w, h, kind }] (api.labels(): a bubble must not cover any of them)
const PLATE_H = 11;
function drawPlate(x, y, job, sel) {   // a plate: the neutral role badge, then the id in 8 px bold type; x, y = its top left corner
  const idw = labelW(job.short, 8) - 6, w = 13 + idw;
  R(x, y, w, PLATE_H, sel ? '#ffd58a' : '#17121cf0'); R(x, y, w, 1, '#ffffff22');
  R(x + 1, y + 1, 9, PLATE_H - 2, BADGE_COL); T(ROLE_LETTER[normRole(job.role)], x + 5.5, y + 5.9, '#fff', 6.5);
  T(job.short, x + 11.5 + idw / 2, y + 5.9, sel ? '#1b1620' : '#f2ead8', 8);
  const r = { x, y, w, h: PLATE_H, kind: 'plate' };
  LABELS.push(r);
  return r;
}
function drawOverlay(c, t) {
  if (c.boxed) return;
  const x = Math.round(c.x), y = Math.round(c.y), sel = selected === c.id, place = c.place, job = c.job;
  const onDesk = !!(c.slot && c.slot.desk), charBase = onDesk ? c.slot.y + 12 : y + 8;
  const w = 13 + labelW(job.short, 8) - 6;
  if (!c.walking && (place === 'help' || place === 'guard')) {   // the id (and why it failed) stand to the right of the head, never on another character
    const px = x + 9, py = y - 20;
    const r = drawPlate(px, py, job, sel);
    if (place === 'help') {
      const why = reasonWord(job), w2 = Math.max(r.w, labelW(why, 6) - 2);
      R(px, py + PLATE_H, w2, 9, sel ? '#ffd58a' : '#3a1218ee'); R(px, py + PLATE_H, 2, 9, '#e74c3c');
      T(why, px + 4, py + PLATE_H + 4.7, sel ? '#5a1a1a' : '#ffb0a6', 6, 'left');
      LABELS.push({ x: px, y: py + PLATE_H, w: w2, h: 9, kind: 'plate' });
    }
    if (sel) { ctx.strokeStyle = '#ffd58a'; ctx.lineWidth = 1; ctx.strokeRect(x - 10.5, y - 29.5, 21, 36); }
    return;
  }
  drawPlate(x - w / 2, charBase, job, sel);
  const sideBySide = !!(onDesk && (c.slot.pool === 'dev' || c.slot.pool === 'stale'));
  if (onDesk && !c.walking) { if (sideBySide) drawIndicators(c, t, Math.ceil(w / 2) + 4, charBase + 5); else drawIndicators(c, t, c.slot.pool === 'research' ? -27 : 0); }   // right of the plate (the research desks are 52 px apart and their sign is above: the icon goes left of the head)
  if (job.state === 'stale' && !c.walking) {   // asleep: probably stopped
    const z = !REDUCED && Math.floor(t * 1.2) % 2 ? -1 : 0;
    T('zZ', x + 10, y - 22 + z, '#f0d878', 8, 'left');
    LABELS.push({ x: x + 8, y: y - 28, w: 16, h: 12, kind: 'icon' });
  }
  // interns
  const n = job.subagents | 0;
  if (n > 0 && !c.leaving && onDesk) {
    const shown = Math.min(n, 3), iy = charBase + (sideBySide ? 14 : 20);
    const ox = sideBySide ? x - Math.ceil(w / 2) - 36 : x - 9;   // left of the plate at a desk
    for (let i = 0; i < shown; i++) drawIntern(ox + i * 9, iy, hsl((c.L.hue2 + i * 70) % 360, 55, 50), t, i * 1.7 + c.ph);
    if (n > 3) T('+' + (n - 3), ox + 3 * 9 + 2, iy - 5, '#fff', 6);
    LABELS.push({ x: ox - 4, y: iy - 16, w: shown * 9 + 3 + (n > 3 ? 10 : 0), h: 17, kind: 'interns' });
  }
  if (sel) { ctx.strokeStyle = '#ffd58a'; ctx.lineWidth = 1; ctx.strokeRect(x - 10.5, y - 29.5, 21, 40); }
}

let bgReady = false;
const drawItems = [], itemPool = [];
function render(t) {
  if (!bgReady) { paintBackground(); bgReady = true; }
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.drawImage(bg, 0, 0);
  ctx.setTransform(SC, 0, 0, SC, 0, 0);
  g = ctx;
  LABELS.length = 0;
  drawProps(t);
  runLayer('drawBehind', t);   // modules: after the background and furniture
  const items = drawItems; items.length = 0;   // one array and its objects are reused by every frame
  let n = 0;
  const add = (y, kind, s, c) => {
    const i = itemPool[n] || (itemPool[n] = {});
    n++; i.y = y; i.kind = kind; i.s = s; i.c = c; items.push(i);
  };
  SLOTS.forEach(s => { if (s.desk && s.occ) add(s.y + 2, 1, s, chars.get(s.occ)); });   // a desk exists only while a job sits at it
  chars.forEach(c => add(c.boxed ? 0 : (c.slot && c.slot.desk && !c.walking) ? c.slot.y - 1 : c.y, 2, null, c));
  sceneItems.forEach(r => { if (r.mod.state === 'ok') add(typeof r.item.y === 'function' ? Number(guardY(r)) : r.item.y, 3, r, null); });
  items.sort((a, b) => a.y - b.y);
  items.forEach(i => {
    if (i.kind === 1) { if (i.s.pool === 'stale') { ctx.save(); ctx.globalAlpha = 0.6; drawDesk(i.s, i.c, t); ctx.restore(); } else drawDesk(i.s, i.c, t); if (i.c && i.c.drawnSeated) drawHands(i.c, t); }
    else if (i.kind === 3) drawSceneItem(i.s, t);
    else drawChar(i.c, t);
  });
  // glass wall of the boardroom in front of the table
  R(172, 176, 308, 3, '#9fd8ee66'); R(172, 40, 2, 139, '#9fd8ee88'); R(478, 40, 2, 139, '#9fd8ee88');
  ctx.save(); ctx.globalAlpha = 0.12; ctx.fillStyle = '#9fd8ee'; ctx.fillRect(172, 40, 308, 138);
  ctx.globalAlpha = 0.2; ctx.fillStyle = '#fff';
  ctx.beginPath(); ctx.moveTo(190, 178); ctx.lineTo(210, 178); ctx.lineTo(260, 40); ctx.lineTo(240, 40); ctx.fill();
  ctx.beginPath(); ctx.moveTo(280, 178); ctx.lineTo(290, 178); ctx.lineTo(330, 40); ctx.lineTo(320, 40); ctx.fill();
  ctx.restore();
  drawLights(t);
  chars.forEach(c => drawOverlay(c, t));
  drawPlates();
  drawSignBadges();
  runLayer('drawFront', t);   // modules: after the characters and their overlays
  drawNight(t);
  drawRegionFocus();
}
function placeCount(place, pool) { return SLOTS.filter(s => s.pool === pool && s.occ).length + (overflow[place] || 0); }
function sessionsUp() { return sessionInfo && Array.isArray(sessionInfo.sessions) ? sessionInfo.sessions.filter(s => s && s.probably_alive).length : 0; }
function noJobs() { return !!lastOk && !jobsById.size; }
function drawRacks(t) {   // one rack lights per running AgentCore session (/api/session); the others stay dark
  const up = sessionsUp();
  for (let i = 0; i < 7 && i < up; i++) {
    const x = 604 + i * 27;
    R(x + 1, 303, 20, 26, '#34404c');
    for (let u = 0; u < 5; u++) {
      const blink = !REDUCED && Math.floor(t * 3 + u * 1.7 + i) % 3 === 0;
      R(x + 3, 305 + u * 5, 3, 2, blink ? '#e8a43a' : '#3ddc84'); R(x + 8, 305 + u * 5, 11, 2, '#3d8bd988');
    }
    R(x + 3, 330, 16, 1, '#3ddc8488');
  }
  if (up > 7) T('+' + (up - 7), 796, 300, '#ffd58a', 6, 'right');
}
function drawQaScreen() {   // the wall screen of the QA lab: pass and fail counts of the newest job that has test counts
  let best = null;
  jobsById.forEach(j => { if (j.tests && (!best || j.id > best.id)) best = j; });
  const x = 722, y = 44, w = 72, h = 46, cx = x + w / 2;
  R(x - 1, y - 1, w + 2, h + 2, '#15191d'); R(x, y, w, h, '#0b1712'); R(x, y, w, 9, '#12301f');
  T('LATEST TESTS', cx, y + 4.8, '#7fe0a8', 6);
  if (!best) { T('no test', cx, y + 24, '#7d9f8c', 6.5); T('runs yet', cx, y + 33, '#7d9f8c', 6.5); return; }
  const p = Number(best.tests.passed) || 0, f = Number(best.tests.failed) || 0;
  T(String(p), x + w * 0.27, y + 19, '#4cd97b', 10); T(String(f), x + w * 0.74, y + 19, f ? '#ff5a4a' : '#5f8570', 10);
  T('pass', x + w * 0.27, y + 28, '#7fe0a8', 6); T('fail', x + w * 0.74, y + 28, f ? '#ff8a80' : '#5f8570', 6);
  const bw = w - 8, pw = Math.round(bw * p / Math.max(1, p + f));
  R(x + 4, y + 33, bw, 3, f ? '#a8342b' : '#1f5c3a'); R(x + 4, y + 33, pw, 3, '#4cd97b');
  T(best.short, cx, y + 41, '#9ab5a6', 6);
}
const FIXED_RECTS = [{ x: 1, y: 2, w: 42, h: 30, kind: 'sign' }, { x: 721, y: 43, w: 74, h: 48, kind: 'screen' }, { x: 596, y: 184, w: 104, h: 15, kind: 'sign' }, { x: 472, y: 296, w: 112, h: 14, kind: 'sign' }];
function drawProps(t) {   // props that carry data: the shelf header, the QA screen, the session racks, the help desk and guard counters, the lamp
  const nDone = placeCount('shelf', 'shelf'), nHelp = placeCount('help', 'help'), nGuard = placeCount('guard', 'guard');
  R(2, 3, 40, 28, '#2c2236'); R(3, 4, 38, 26, '#1f4d34');
  T('DONE ' + nDone, 22, 11.5, '#baf5cf', 8);
  if (overflow.shelf) T('+' + overflow.shelf + ' more', 22, 23.5, '#ffd58a', 6.5); else T('shelf', 22, 23.5, '#7fcf9f', 6);
  drawQaScreen();
  drawRacks(t);
  const pulse = REDUCED || Math.floor(t * 2) % 2;
  R(688, 180, 6, 5, nHelp ? (pulse ? '#ff5a4a' : '#a02a24') : '#4a3036'); if (nHelp) { R(686, 177, 10, 2, '#ff5a4a55'); }
  R(476, 298, 10, 8, nGuard ? (pulse ? '#ffb040' : '#a06a20') : '#2a2a10');
  T(nHelp ? nHelp + ' waiting' + (overflow.help ? ' (' + overflow.help + ' hidden)' : '') : 'no tickets', 648, 192, nHelp ? '#ff9d92' : '#a08890', 6.5);
  T(nGuard ? nGuard + ' waiting' : 'no one', 566, 303.5, nGuard ? '#ffc870' : '#a09080', 6.5);
  if (noJobs()) drawLamp(t);
}
const LAMP = { x: 236, y: 290 };
function drawLamp(t) {   // the one lamp that stays on when there is no job
  const { x, y } = LAMP;
  R(x - 5, y, 10, 2, '#3a2c46'); R(x - 1, y - 24, 2, 24, '#5a4a68'); R(x - 7, y - 32, 14, 9, '#ffd58a'); R(x - 7, y - 32, 14, 2, '#fff1c0'); R(x - 4, y - 23, 8, 1, '#c89a50');
}
function drawLights(t) {   // a room nobody works in is dimmed; the help desk glows red and the guard post amber while someone waits there
  const used = {};
  SLOTS.forEach(s => { if (s.occ) used[s.pool] = (used[s.pool] || 0) + 1; });
  const empty = noJobs();
  const fill = (z, col) => { ctx.fillStyle = col; ctx.fillRect(z[0], z[1], z[2], z[3]); };
  if (!empty) {
    ['ceo', 'board', 'qa', 'dev', 'ops'].forEach(r => { if (!used[r]) fill(ROOMS[r], 'rgba(16,10,34,0.32)'); });
    if (!used.research) fill(ROOMS.research, 'rgba(16,10,34,0.2)');
    if (!used.stale) fill(ROOMS.stale, 'rgba(14,18,48,0.3)');
  }
  const pulse = REDUCED ? 0.5 : 0.5 + 0.5 * Math.sin(t * 3.2);
  [['help', used.help, '255,50,50'], ['guard', used.guard, '255,170,40']].forEach(([r, n, rgb]) => {
    const z = ROOMS[r];
    if (n) {
      const gl = ctx.createLinearGradient(0, z[1], 0, z[1] + z[3]);
      gl.addColorStop(0, 'rgba(' + rgb + ',' + (0.22 + 0.08 * pulse) + ')'); gl.addColorStop(1, 'rgba(' + rgb + ',' + (0.08 + 0.05 * pulse) + ')');   // a tint, not a wall of colour: the border and the counter carry the alarm
      ctx.fillStyle = gl; ctx.fillRect(z[0], z[1], z[2], z[3]);
      ctx.strokeStyle = 'rgba(' + rgb + ',' + (0.55 + 0.35 * pulse) + ')'; ctx.lineWidth = 1.5; ctx.strokeRect(z[0] + 1.5, z[1] + 1.5, z[2] - 3, z[3] - 3);
    } else if (!empty) fill(z, 'rgba(16,10,34,0.32)');
  });
  // the sign of a dim room stays lit, softly
  SIGNS.forEach(s => {
    if (s.fixed || empty || used[s.room]) return;
    ctx.save(); ctx.globalAlpha = 0.9; sign(s.str, s.x, s.y, s.size, s.align); ctx.restore();
  });
}
function drawNight(t) {   // no job at all: after everything else (the wall boards too) the lights go off, only the lamp stays on; the signs stay lit
  if (!noJobs()) return;
  const gl = ctx.createRadialGradient(LAMP.x, LAMP.y - 24, 14, LAMP.x, LAMP.y - 24, 190);
  gl.addColorStop(0, 'rgba(8,6,24,0)'); gl.addColorStop(0.35, 'rgba(8,6,24,0.45)'); gl.addColorStop(1, 'rgba(8,6,24,0.78)');
  ctx.fillStyle = gl; ctx.fillRect(0, 0, OW, H);
  SIGNS.forEach(s => {
    if (s.fixed) return;
    ctx.save(); ctx.globalAlpha = 0.9; sign(s.str, s.x, s.y, s.size, s.align); ctx.restore();
  });
  drawGardener(t);
}
/* ---- no job at all: one character waters the plants, the cat sleeps by the lamp */
const GARDENER = { id: 'gardener', L: look('gardener'), job: { role: 'research', activity: 'idle', state: 'running' }, ph: 1.3, x: 0, y: 0, walking: false };
const GARDEN_SPEED = 70, GARDEN_WATER_S = 4.5;
function gardenerAt(t) {   // the position, whether he walks and which way the can points; a loop over the plants, a pause at each
  const spots = PLANTS.map(p => [p[0] + (p[0] < 400 ? 15 : -15), p[1] + 3]);
  const legs = spots.map((s, i) => { const a = spots[(i + spots.length - 1) % spots.length]; return Math.hypot(s[0] - a[0], s[1] - a[1]) / GARDEN_SPEED; });
  const cycle = legs.reduce((a, b) => a + b, 0) + spots.length * GARDEN_WATER_S;
  let k = t % cycle;
  for (let i = 0; i < spots.length; i++) {
    const a = spots[(i + spots.length - 1) % spots.length], b = spots[i], dir = PLANTS[i][0] < 400 ? -1 : 1;
    if (k < legs[i]) { const f = k / legs[i]; return { x: a[0] + (b[0] - a[0]) * f, y: a[1] + (b[1] - a[1]) * f, walk: true, dir }; }
    k -= legs[i];
    if (k < GARDEN_WATER_S) return { x: b[0], y: b[1], walk: false, dir };
    k -= GARDEN_WATER_S;
  }
  return { x: spots[0][0], y: spots[0][1], walk: false, dir: -1 };
}
function drawGardener(t) {
  const s = gardenerAt(REDUCED ? 0 : t), x = Math.round(s.x), y = Math.round(s.y), dir = s.dir;
  const gl = ctx.createRadialGradient(x, y - 10, 3, x, y - 10, 46); gl.addColorStop(0, 'rgba(255,214,130,0.34)'); gl.addColorStop(1, 'rgba(255,214,130,0)');
  ctx.fillStyle = gl; ctx.fillRect(x - 46, y - 56, 92, 92);
  GARDENER.x = x; GARDENER.y = y; GARDENER.walking = s.walk;
  drawPerson(GARDENER, t, false);
  const cy = y - 9;
  R(x + dir * 7, cy, 7, 5, '#6c7a89'); R(x + dir * 7, cy, 7, 1, '#9fb0bf');   // the watering can
  if (!s.walk) {
    R(x + dir * 14, cy - 1, 4, 2, '#6c7a89');
    for (let i = 0; i < 3; i++) { const f = REDUCED ? i / 3 : (t * 2.2 + i / 3) % 1; R(x + dir * (18 + i * 1.5), cy + f * 13, 1, 2, '#6ab8f0'); }
  }
}
function needLook(room) {   // jobs of this role that need a look: failed, blocked or stale (they wait at the help desk, the guard or a night desk)
  let n = 0;
  jobsById.forEach(j => { const k = stateKey(j); if ((k === 'failed' || k === 'blocked' || k === 'stale') && normRole(j.role) === room) n++; });
  return n;
}
function drawSignBadges() {   // a small red count on a room sign: jobs of that role that need a look
  SIGNS.forEach(s => {
    if (s.fixed || s.room === 'help' || s.room === 'guard') return;
    const n = needLook(s.room);
    if (!n) return;
    const r = s.rect, bx = r.x + r.w, by = r.y - 6;
    R(bx - 1, by - 1, 11, 11, '#2a0f12'); R(bx, by, 9, 9, '#d94141'); R(bx, by, 9, 1, '#ff8a80');
    T(n > 9 ? '9+' : String(n), bx + 4.5, by + 4.8, '#fff', n > 9 ? 5.5 : 7);
  });
}
function drawPlates() {   // "+N": jobs that found no spot in a full place
  if (overflow.stale) plate(452, 380, '+' + overflow.stale + ' stale', '#7a8190');
  if (overflow.guard) plate(528, 383, '+' + overflow.guard + ' more waiting', '#e8a43a');
  if (overflow.desk) plate(300, 192, '+' + overflow.desk + ' running, no free desk', '#3d8bd9');
}
function plate(x, y, text, col) {
  const w = labelW(text, 6) + 2;
  R(x - w / 2, y, w, 9, '#1b1620ee'); R(x - w / 2, y, w, 1, col); T(text, x, y + 5, '#f2ead8', 6);
  LABELS.push({ x: x - w / 2, y, w, h: 9, kind: 'plate' });
}
function guardY(r) { let y = 0; guard(r.mod, 'the y of a scene item', () => { y = r.item.y(); }); return isFinite(y) ? y : 0; }

/* ------------------------------------------------------------ header / panel */
/* One function counts the jobs by state. The header and the tab title call it, so they cannot disagree.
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
  filters.state = k; applyFilters();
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
  const dt = dayTotal(), dc = $('dayCost'), dtxt = dt === null ? '' : 'today ' + money(dt);
  if (dc.textContent !== dtxt) dc.textContent = dtxt;
  const a = $('age');
  a.textContent = lastOk ? 'updated ' + Math.max(0, Math.floor((Date.now() - lastOk) / 1000)) + 's ago' : 'waiting for data';
  const b = $('banner');
  jobsStale = !!(apiError && lastOk && Date.now() - lastOk > 3 * pollMs);   // the jobs on screen are old, not current
  const mins = Math.floor((Date.now() - lastOk) / 60000);
  const msg = authLost ? LINK_GONE : apiError ? 'API error: ' + apiError + (jobsStale ? ' (the jobs shown are from ' + (mins ? mins + ' min' : 'under 1 min') + ' ago)' : '') : '';   // rewriting a role=alert node makes screen readers repeat it
  document.querySelector('main').classList.toggle('stale', jobsStale);
  document.body.classList.toggle('api-stale', jobsStale);   // the strip and the count chips are outside main
  if (b.textContent !== msg) b.textContent = msg;
  const shown = msg ? 'block' : 'none';
  if (b.style.display !== shown) b.style.display = shown;
  updateTitle(); tickPanel(); updateFilterInfo(); renderTimeline();
}
// The tab title carries the counts, so a background tab shows when something finished or needs a look.
function updateTitle() {
  const c = stateCounts(), parts = [];
  ['running', 'blocked', 'failed', 'stale'].forEach(k => { if (c[k]) parts.push(c[k] + ' ' + k); });
  const title = (jobsStale ? '(stale) ' : '') + (parts.length ? '(' + parts.join(', ') + ') ' : '') + (DEMO ? 'Nightshift office (DEMO data)' : 'Nightshift office');
  if (document.title !== title) document.title = title;
}
// The sessions ns recorded on this machine (the server reads state.json; AWS is not asked). They feed the session events and
// api.session(); the billed-session warning is the help desk chip (m-helpdesk.js).
let sessionInfo = null;
let trustedRepos = [];   // owner/repo of the remotes of the repository ns office was started in; [] = unknown
function pollSession() {
  let p;
  try { p = api('/api/session'); } catch (e) { return; }
  p.then(d => { sessionInfo = d && Array.isArray(d.sessions) ? d : null; if (sessionInfo) { try { diffSessions(sessionInfo); } catch (e) { console.error('Nightshift office: the session diff failed: ' + (e && e.message)); } } trustedRepos = d && Array.isArray(d.trusted_repos) ? d.trusted_repos.filter(x => typeof x === 'string') : []; }).catch(() => { sessionInfo = null; });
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
    jobsBusy = false; pollMs = nextPollMs(); if (!authLost) pollTimer = setTimeout(pollJobs, pollMs); updateHeader();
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
  if (k === 'failed') return [reasonOf(j), exitNext(j.exit_code, j.mode)];
  if (k === 'blocked') {
    const g = j.result && j.result.counts && j.result.counts.guard && j.result.counts.guard.length ? j.result.counts.guard[j.result.counts.guard.length - 1] : null;
    return [reasonOf(j), g && g.hint ? String(g.hint) : 'the guard refused a command: the ns-guard BLOCKED line in the log says which'];
  }
  if (k === 'stale') return [reasonOf(j), 'the job has probably stopped (its session may have ended): ns logs shows the end of the log'];
  if (k === 'done') return ['finished, exit code 0', ''];
  const now = String(j.last_tool || j.last_line || '').replace(/\s+/g, ' ').trim().slice(0, 160);   // what it is doing right now
  return [String(j.activity || 'working'), now ? 'latest: ' + now : ''];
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
    br.appendChild(document.createTextNode('branch: ' + String(j.branch) + (j.branch_source === 'result' ? ' (from result.json)' : '')));
    const lk = boardLink(j);
    if (lk) { const a = linkEl(lk, 'link'); br.appendChild(a); }
  } else br.appendChild(document.createTextNode(j.state === 'finished' || j.state === 'stale' ? 'branch: none (nothing was pushed)' : 'branch: none yet'));   // the row is always there
  const saved = resultText(j.result);
  if (saved) { const w = document.createElement('div'); w.textContent = 'saved work: ' + saved; br.appendChild(w); }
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
  row(dl, 'exit code', j.exit_code === null || j.exit_code === undefined ? '-' : String(j.exit_code) + (exitLong(j.exit_code, j.mode) ? ' (' + exitLong(j.exit_code, j.mode) + ')' : ''));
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
  const cost = costText(j.result && j.result.usage); if (cost) row(dl, 'cost', cost);
  if (j.error_line) row(dl, 'last error', String(j.error_line));
  $('pNote').textContent = cnt ? 'The tool, sub-agent and block counts cover the whole log.'
    : 'The tool, sub-agent and block counts come from the last 16 KB of the log' + (j.state === 'finished' ? '.' : ' so far.');
  tickPanel();
  // only the commands that fit the state: a live job is attached to or cancelled; one that ended is read or resumed
  const live = j.state === 'running';
  $('bAttach').textContent = 'ns attach'; $('bAttach').title = 'Copy: ns attach --job ' + shortOf(j); $('bAttach').hidden = !live;
  $('bCancel').textContent = 'ns cancel'; $('bCancel').title = 'Copy: ns cancel ' + shortOf(j); $('bCancel').hidden = !live;
  $('bLogs').textContent = 'ns logs'; $('bLogs').title = 'Copy: ns logs ' + shortOf(j); $('bLogs').hidden = live;
  $('bResume').textContent = 'ns resume'; $('bResume').title = 'Copy: ns resume ' + shortOf(j); $('bResume').hidden = live || j.mode === 'exec';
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
    logFor = id; logOff = -1; resetLog(); stick = true; logGen++;
    clearTimeout(logTimer); pollLog(logGen);
  }
}
function closePanel() {
  if (pendingJob && !selected) { pendingJob = null; writeHash(); }
  if (!selected && !logFor) return;
  const panel = $('panel'), inside = panel.contains(document.activeElement);
  selected = null; pendingJob = null; logFor = null; logGen++; clearTimeout(logTimer); panel.classList.remove('open'); renderBoards(); layout(); renderTimeline(); writeHash();
  reconcile();   // the jobs that changed state while the panel was open walk to their new place now
  if (inside) {   // focus must not fall back to <body>
    let back = typeof opener === 'string' ? Array.from(document.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === opener) : opener;
    if (!back || !back.isConnected) back = cv;
    back.focus({ preventScroll: true });
  }
  opener = null;
}
// The raw log text is kept (up to 400000 characters) so the view can be filtered and copied.
let logRaw = '', logToolsOnly = false;
const TOOL_LINE = /^\[tool\]|ns-guard BLOCKED|^ns: /;
let logQuery = '', logMarks = [], logCur = -1;   // the log search: the text to find, its <mark> nodes and the current one
function resetLog() { logMarks = []; logCur = -1; $('lSearchInfo').textContent = ''; term.textContent = ''; logNode = document.createTextNode(''); term.appendChild(logNode); logLen = 0; logRaw = ''; }
function logView() { return logToolsOnly ? logRaw.split('\n').filter(l => TOOL_LINE.test(l)).join('\n') : logRaw; }
let logJump = false;   // the next showLog scrolls to the current search hit
function showLog() {   // draw the whole kept log again (after changing the filter)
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
  logJump = true; showLog();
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
$('lTools').addEventListener('click', () => {
  logToolsOnly = !logToolsOnly; $('lTools').setAttribute('aria-pressed', logToolsOnly ? 'true' : 'false');
  showLog();
});
$('lCopy').addEventListener('click', () => { if (logRaw) copy(logRaw, 'the log (' + logRaw.length + ' characters)'); });
function pollLog(gen) {
  if (authLost) return;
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
    $('termInfo').textContent = d.done ? 'log complete' : (d.live ? 'live copy of the log, updated about once a minute' : 'live, refreshing every 2 s');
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
  lines.push('- state: ' + k + (j.exit_code === null || j.exit_code === undefined ? '' : ', exit code ' + j.exit_code + (exitLong(j.exit_code, j.mode) ? ' (' + exitLong(j.exit_code, j.mode) + ')' : '')));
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
$('bAttach').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('ns attach --job ' + shortOf(j)); });
$('bLogs').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('ns logs ' + shortOf(j)); });
$('bCancel').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('ns cancel ' + shortOf(j)); });
$('bResume').addEventListener('click', () => { const j = jobsById.get(selected); if (j) copy('ns resume ' + shortOf(j) + ' \"what to do next\"'); });
$('pClose').addEventListener('click', closePanel);

/* ------------------------------------------------------------ pull request pins: state and link helpers (the wall board is m-boards.js) */
function bucket(j) {
  if (j.state === 'finished') return j.exit_code === 0 ? 'done' : 'fail';
  return j.activity === 'blocked' ? 'block' : 'prog';
}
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
  if (b === 'fail') return ['failed' + (j.exit_code === null || j.exit_code === undefined ? '' : ' (' + j.exit_code + (exitShort(j.exit_code, j.mode) ? ' ' + exitShort(j.exit_code, j.mode) : '') + ')'), 's-fail'];
  if (b === 'block') return ['blocked', 's-block'];
  return [j.state === 'stale' ? 'stale' : 'running', 's-prog'];
}
/* ------------------------------------------------------------ filters */
const filters = { role: '', state: '', repo: '', batch: '', text: '' };
const NO_BATCH = '(no batch)';
const FILTER_STATES = ['running', 'blocked', 'done', 'failed', 'stale', 'attention'];
const ATTENTION_STATES = ['failed', 'blocked', 'stale'];   // the state filter 'attention' (the strip's +N more) shows these
function filterActive() { return !!(filters.role || filters.state || filters.repo || filters.batch || filters.text); }
function jobMatches(j) {
  if (filters.role && normRole(j.role) !== filters.role) return false;
  if (filters.state && (filters.state === 'attention' ? ATTENTION_STATES.indexOf(stateKey(j)) < 0 : stateKey(j) !== filters.state)) return false;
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
  const repos = new Set();   // the state filter is the header count chips, the batch filter is the batch chips
  jobsById.forEach(j => { if (j.repo) repos.add(j.repo); });
  fillSelect($('fRole'), 'role', ROLES, filters.role);
  fillSelect($('fRepo'), 'repo', Array.from(repos).sort(), filters.repo);
  const showRepo = repos.size > 1 || !!filters.repo;   // a filter with one choice is noise
  if ($('lRepo').hidden === showRepo) $('lRepo').hidden = !showRepo;
}
function renderEmptyCard(em) {   // 3 steps for a developer who has no job yet
  const key = 'card:' + developer;
  if (em.dataset.key === key) return;
  em.dataset.key = key; em.textContent = '';
  const h = document.createElement('div'); h.textContent = 'No jobs for developer ' + developer + ' yet. Three steps to the first one:'; h.style.fontWeight = '700';
  const ol = document.createElement('ol'); ol.style.cssText = 'text-align:left;margin:6px 0 4px;padding-left:22px';
  [['Check your setup: ', 'ns doctor'], ['Start a job: ', 'ns run "your task"'], ['Keep this tab open: ', 'the job appears here within seconds']].forEach(([lead, tail], i) => {
    const li = document.createElement('li'); li.appendChild(document.createTextNode(lead));
    if (i < 2) { const c = document.createElement('code'); c.textContent = tail; li.appendChild(c); } else li.appendChild(document.createTextNode(tail));
    ol.appendChild(li);
  });
  em.appendChild(h); em.appendChild(ol);
}
function updateFilterInfo() {
  let n = 0; jobsById.forEach(j => { if (jobMatches(j)) n++; });
  const msg = filterActive() ? n + ' of ' + jobsById.size + ' jobs match' : '';
  const el = $('fInfo'); if (el.textContent !== msg && !notifyMsg) el.textContent = msg;
  $('bClear').hidden = !filterActive();
  const nothing = !!lastOk && !jobsById.size, em = $('emptyMsg');
  if (em.hidden === nothing) em.hidden = !nothing;
  if (nothing) renderEmptyCard(em);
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
  ['fRole', 'fRepo'].forEach(id => { $(id).value = ''; });
  applyFilters();
}
$('bClear').addEventListener('click', clearFilters);
/* The address hash keeps the filters, the view and the open job: #role=dev&state=failed&q=text&view=timeline&job=ID.
   Values are checked when read (a list, a pattern or a length), only ever shown with textContent, and the token is never written. */
// The flags in the address (#off=a,b and #debug=rooms) are read once; writeHash keeps them. (Declared before readHash: the early setTimeline calls writeHash.)
const hashFlags = new URLSearchParams(location.hash.replace(/^#/, ''));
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
[['fRole', 'role'], ['fRepo', 'repo']].forEach(([id, key]) => {
  $(id).addEventListener('change', () => { filters[key] = $(id).value; applyFilters(); });
});
$('fText').addEventListener('input', () => { filters.text = $('fText').value.trim(); applyFilters(); });

/* ------------------------------------------------------------ batches: one chip per ns fan or ns flow, with progress */
let batchKey = '';
const BATCH_REUSE_SECONDS = 8 * 3600;   // a ns fan or ns flow run cannot last longer than a session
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
      applyFilters();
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
    if (!jobs.length) { const e = document.createElement('div'); e.className = 'tl-empty'; e.textContent = !jobsById.size ? (lastOk ? 'No jobs yet. Run ns doctor, then ns run "your task".' : 'waiting for data') : (filterActive() && !matching.length ? 'no job matches the filters' : 'no job has a start time yet') + (hiddenNote ? ' (' + hiddenNote + ')' : ''); box.appendChild(e); return; }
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
  $('bView').textContent = timelineOn ? 'Show office view' : 'Show timeline view';
  $('timeline').hidden = !timelineOn; $('stage').style.display = timelineOn ? 'none' : '';
  if (timelineOn) renderTimeline(); else layout();
  writeHash();
}
$('bView').addEventListener('click', () => setTimeline(!timelineOn));

/* ------------------------------------------------------------ notifications (opt in) */
// A browser notification when a job finishes, fails or gets blocked while this tab is in the background. It carries
// only the role, the short id and the state, never the prompt or the log. The choice is the one value kept in localStorage.
let notifyOn = false, notifyMsg = '', prevKeys = null;
const NOTIFY_KEY = 'nsOfficeNotify';
function setNotify(on) {
  notifyOn = on;
  try { localStorage.setItem(NOTIFY_KEY, on ? '1' : '0'); } catch (e) { /* storage may be blocked: the choice then lasts for this page only */ }
  const b = $('bNotify'); b.textContent = 'Notify me when a job ends (' + (on ? 'on' : 'off') + ')'; b.setAttribute('aria-checked', on ? 'true' : 'false');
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
        const why = k === 'failed' ? exitShort(j.exit_code, j.mode) : '';
        new Notification('ns job ' + shortOf(j) + ' ' + k, { body: normRole(j.role) + (why ? ', ' + why : ''), tag: 'ns-' + j.id });
      } catch (e) { /* a blocked or unsupported notification is not worth an error */ }
    });
  }
  prevKeys = now;
}

function money(v) { return '$' + (v < 0.01 && v > 0 ? v.toFixed(4) : v.toFixed(2)); }
function costText(u) {   // "$0.42 (reported), 12 turns, 3 min", or '' when the job has no usage numbers
  if (!u || typeof u !== 'object') return '';
  const bits = [];
  if (typeof u.cost_usd === 'number') bits.push(money(u.cost_usd) + (u.cost_source === 'reported' ? ' (reported)' : ''));
  if (typeof u.turns === 'number') bits.push(u.turns + ' turns');
  if (typeof u.duration_ms === 'number') bits.push(Math.max(1, Math.round(u.duration_ms / 60000)) + ' min of model time');
  return bits.join(', ');
}
function dayTotal() {   // the reported cost of the jobs that ended today (local time); null when none reported a cost
  const start = new Date(); start.setHours(0, 0, 0, 0);
  let sum = 0, n = 0;
  jobsById.forEach(j => { const u = j.result && j.result.usage, at = j.result && j.result.ended_at;
    if (u && typeof u.cost_usd === 'number' && typeof at === 'number' && at * 1000 >= start.getTime()) { sum += u.cost_usd; n++; } });
  return n ? sum : null;
}
function boardLink(j) {   // the pull request or compare link of a job: { kind, href, repo, trusted } or null (trusted: a remote of this folder; with no remotes known no link is clickable)
  const links = j.links && typeof j.links === 'object' ? j.links : {};
  const kind = safeGithubUrl(links.pr) ? 'pr' : (safeGithubUrl(links.compare) ? 'compare' : null);
  if (!kind) return null;
  const href = safeGithubUrl(links[kind]), repo = linkRepo(href);
  return { kind, href, repo, trusted: trustedRepos.length > 0 && trustedRepos.includes(repo) };
}
function linkEl(lk, cls) {   // an <a> for a link into a remote of this folder; a link to another or an unknown repository is plain text: the job wrote it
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
let boardsKey = '', boardsVer = 0;   // boardsVer counts the changes: the wall board of m-boards.js redraws when it changes
function renderBoards() {
  renderAttention();
  const key = selected + '|' + JSON.stringify(filters) + '|' + JSON.stringify(Array.from(jobsById.values()));
  if (key === boardsKey) return;   // nothing changed
  boardsKey = key; boardsVer++;
}
/* ------------------------------------------------------------ attention strip: the failed and blocked jobs, one line each */
const NARROW = window.matchMedia('(max-width: 699px)');
const attnMax = () => NARROW.matches ? 3 : 5;
function reasonOf(j) {   // one line: why a failed, blocked or stale job needs a look
  const k = stateKey(j);
  if (k === 'failed') {
    const code = j.exit_code, r = j.mode !== 'exec' && j.result && j.result.reason ? String(j.result.reason) : '';   // an exec job has no branch, so the no-branch reason only adds noise
    return (exitLong(code, j.mode) ? 'exit ' + code + ': ' + exitLong(code, j.mode) : (code === null || code === undefined ? 'failed' : 'exit ' + code)) + (r ? ' - ' + r : '');
  }
  if (k === 'blocked') return j.blocked_last ? 'blocked by the guard: ' + String(j.blocked_last) : 'blocked by the guard';
  if (k === 'stale') return 'no heartbeat lately, probably stopped';
  return '';
}
function attentionJobs() {   // failed first, then blocked, then stale; newest first inside each (job ids start with the start time)
  const rank = { failed: 0, blocked: 1, stale: 2 };
  return Array.from(jobsById.values()).filter(j => stateKey(j) in rank)
    .sort((a, b) => (rank[stateKey(a)] - rank[stateKey(b)]) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
}
let attnKey = '';
function renderAttention() {
  const box = $('attn'), list = attentionJobs();
  const key = list.map(j => j.id + stateKey(j) + '|' + (j.summary || '') + '|' + reasonOf(j)).join('\n') + '#' + selected + '#' + attnMax() + '#' + filters.state;
  if (key === attnKey) return;
  attnKey = key;
  box.textContent = '';
  box.hidden = !list.length;
  if (!list.length) return;
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.focusKey : null;
  list.slice(0, attnMax()).forEach(j => {
    const k = stateKey(j), b = document.createElement('button'); b.type = 'button'; b.className = 'arow'; b.dataset.focusKey = 'attn:' + j.id;
    const mk = (cls, text) => { const e = document.createElement('span'); e.className = cls; e.textContent = text; return e; };
    b.appendChild(mk('st ' + k, k)); b.appendChild(mk('who', normRole(j.role) + ' ' + shortOf(j)));
    b.appendChild(mk('task', String(j.summary || ''))); b.appendChild(mk('why', reasonOf(j)));
    b.title = k + ' ' + normRole(j.role) + ' ' + shortOf(j) + ': ' + String(j.summary || '') + ' | ' + reasonOf(j);
    b.addEventListener('click', () => select(j.id));
    box.appendChild(b);
  });
  if (list.length > attnMax()) {
    const rest = list.slice(attnMax()), seen = {};
    rest.forEach(j => { const k = stateKey(j); seen[k] = (seen[k] || 0) + 1; });
    const kinds = ATTENTION_STATES.filter(k => seen[k]), one = kinds.length === 1, on = filters.state === (one ? kinds[0] : 'attention');
    const m = document.createElement('button'); m.type = 'button'; m.className = 'more'; m.dataset.focusKey = 'attn:more';
    m.textContent = '+' + rest.length + ' more' + (one ? ' ' + kinds[0] : ': ' + kinds.map(k => seen[k] + ' ' + k).join(', '));
    m.title = (one ? 'Show only ' + kinds[0] + ' jobs' : 'Show all jobs that need a look (failed, blocked and stale)') + (on ? ' (pressed: click to show all)' : '');
    m.setAttribute('aria-pressed', on ? 'true' : 'false');
    m.addEventListener('click', () => setStateFilter(filters.state === (one ? kinds[0] : 'attention') ? '' : (one ? kinds[0] : 'attention')));
    box.appendChild(m);
  }
  if (focused) { const again = Array.from(box.querySelectorAll('[data-focus-key]')).find(el => el.dataset.focusKey === focused); if (again && document.activeElement !== again) again.focus({ preventScroll: true }); }
}

/* ------------------------------------------------------------ layout: integer scale where possible */
function layout() { layoutCanvas(); camReapply(); }
function layoutCanvas() {
  const st = $('stage');
  const cs = getComputedStyle(st);
  const availW = st.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  const availH = st.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
  DPR = window.devicePixelRatio || 1;
  const fit = Math.max(DPR, Math.min(availW * DPR / OW, availH * DPR / H));   // never below 1 CSS px per logical px: the stage scrolls instead of clipping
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
    if (c.boxed) { if (p.x >= c.x - c.slot.w / 2 && p.x <= c.x + c.slot.w / 2 && p.y >= c.y - c.slot.h / 2 - 1 && p.y <= c.y + c.slot.h / 2 + 1) best = c; return; }
    const right = !c.walking && (c.place === 'help' || c.place === 'guard') ? 56 : 17;   // the plate counts: at the help desk and the guard it stands right of the head
    if (!c.boxed && p.x >= c.x - (right === 56 ? 10 : 17) && p.x <= c.x + right && p.y >= c.y - 28 && p.y <= c.y + 22) { if (!best || c.y > best.y) best = c; }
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
function menuItems() { return Array.from(menu.querySelectorAll('button')).filter(b => !b.hidden); }
function closeMenu(refocus) {
  if (menu.hidden) return;
  menu.hidden = true; menuBtn.setAttribute('aria-expanded', 'false');
  if (refocus) menuBtn.focus({ preventScroll: true });
}
function openMenu() {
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
function placeLegend() { legend.style.top = Math.round(document.querySelector('header').getBoundingClientRect().bottom + 4) + 'px'; }   // under the header, however far it wraps
window.addEventListener('resize', () => { if (!legend.hidden) placeLegend(); });
$('bLegendClose').addEventListener('click', () => toggleLegend(false, true));
function toggleLegend(on, refocus) {
  if (on) placeLegend();
  legend.hidden = !on; helpBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
  if (!on && refocus) helpBtn.focus({ preventScroll: true });
}
helpBtn.addEventListener('click', () => { closeMenu(false); toggleLegend(legend.hidden, false); });
document.addEventListener('click', ev => {   // a click anywhere else closes the menu and the legend
  if (!menu.hidden && !$('moreWrap').contains(ev.target)) closeMenu(false);
  if (!legend.hidden && ev.target !== helpBtn && !legend.contains(ev.target)) toggleLegend(false, false);
});
function isTyping(el) { return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable === true); }
function navOrder() { return order.filter(id => jobMatches(jobsById.get(id) || {})); }   // the jobs j and k step through: those the filters show
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
    const el = document.activeElement;
    if (!menu.hidden) { closeMenu(true); return; }
    if (!legend.hidden) { toggleLegend(false, legend.contains(el)); return; }   // focus goes back to ? only when it was inside the legend
    if (openModal && nsEscape(ev)) return;
    if (isTyping(el)) {   // Escape in a field clears or leaves the field; it must not close the panel
      if (el.id === 'fText' && el.value) { el.value = ''; filters.text = ''; applyFilters(); } else if (el.id === 'lSearch' && el.value) { el.value = ''; setLogQuery(''); } else el.blur();
      return;
    }
    if (nsEscape(ev)) return;   // a zoomed camera: Escape zooms out first
    closePanel(); return;
  }
  if (ev.ctrlKey || ev.metaKey || ev.altKey || isTyping(document.activeElement)) return;
  if (menu.contains(document.activeElement) || legend.contains(document.activeElement)) return;   // the menu and the legend own their keys
  const nav = navOrder();
  if (ev.key === '/') { ev.preventDefault(); $('fText').focus(); }
  else if (ev.key === 't') setTimeline(!timelineOn);
  else if (ev.key === 'r') { forceFresh = true; pollJobs(); }   // read the list now, not at the next slow poll
  else if (ev.key === 'j' || ev.key === 'k') {   // next or previous job among those the filters show
    if (!nav.length) return;
    const at = nav.indexOf(selected), step = ev.key === 'j' ? 1 : -1;
    select(nav[at < 0 ? (step > 0 ? 0 : nav.length - 1) : (at + step + nav.length) % nav.length]);
  }
});

if (readHash()) setTimeline(true);
window.addEventListener('hashchange', () => {   // an edited address applies at once
  const tl = readHash();
  if (tl !== timelineOn) setTimeline(tl);
  refreshFilterOptions(); applyFilters();
  if (pendingJob && jobsById.has(pendingJob)) { const want = pendingJob; pendingJob = null; select(want); }
});
NARROW.addEventListener('change', () => { attnKey = ''; renderAttention(); });
refreshFilterOptions();
/* ------------------------------------------------------------ modules (window.nsOffice) */
// A module is a plain script office_static/m-NAME.js that calls nsOffice.register({ name, init(api), drawBehind, drawFront }).
// Every call into a module is wrapped: a module that throws is reported once on the console and switched off alone.
const THEME = Object.freeze({
  ink: '#e8e0d0', muted: '#9d8fb0', paper: '#f4f6f8', paperInk: '#20242b',
  wallDark: '#3a2c46', floor: '#c68b52', floorDark: '#8f5f33', carpet: '#7a2f3b', metal: '#3c434d',
  accent: '#ffd58a', good: '#3cb371', bad: '#d62839', warn: '#e6a23c', info: '#3d8bd9', blocked: '#e67e22', stale: '#8a8a92',
  signInk: '#ffe9b8', signPlate: '#1d1624',
  panel: '#231c29', panelEdge: '#3d3247', shadow: '#00000044',
  roles: Object.freeze(Object.assign({}, ROLE_COL)),
});
const PREF_PREFIX = 'ns-office-pref-';
const PREF_KEY = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const MODULE_NAME = /^[a-z][a-z0-9-]{0,31}$/;
const EVENT_NAMES = ['job:new', 'job:running', 'job:finished', 'job:failed', 'job:blocked', 'job:stale', 'job:resumed',
  'batch:new', 'batch:done', 'session:up', 'session:down', 'tick', 'pref'];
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
  try { console.error('Nightshift office: module "' + mod.name + '" is switched off after an error in ' + where + ': ' + mod.error); } catch (e) { /* no console */ }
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
  try { diffJobs(list, askedFor); } catch (e) { console.error('Nightshift office: the event diff failed: ' + (e && e.message)); }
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
      const opener = document.activeElement, tid = 'nso-title-' + (++modalSeq);
      const body = el('div', { className: 'nso-body' });
      const closeBtn = el('button', { type: 'button', text: 'close', 'aria-label': 'Close' });
      const box = el('div', { className: 'nso-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': tid, tabindex: '-1' },
        [el('div', { className: 'nso-head' }, [el('strong', { id: tid, text: String(opts.title || mod.name).slice(0, 120) }), closeBtn]), body]);
      const overlay = el('div', { className: 'nso-overlay' }, [box]);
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
function nsEscape(ev) {   // Escape: first the module panel, then the camera. True when it was used.
  if (openModal) { openModal.close(); return true; }
  if (cam.rect && !isTyping(document.activeElement)) { camera.reset(); return true; }
  return false;
}

/* the api of one module */
function makeApi(mod) {
  const demo = Object.freeze({
    active: DEMO,
    want(name) { return !!(DEMO && window.nsDemo && window.nsDemo.want && window.nsDemo.want(String(name))); },
    step() { return !!(DEMO && window.nsDemo && window.nsDemo.step && window.nsDemo.step()); },
  });
  return Object.freeze({
    name: mod.name,
    world: Object.freeze({ w: OW, h: H }),
    demo, theme: THEME, prefs, camera,
    boards: Object.freeze({   // the page's pull request data, for the wall board (m-boards.js); the functions only read the job they get
      version: () => boardsVer, selected: () => selected, filters: () => Object.assign({}, filters), active: filterActive, clear: clearFilters,
      matches: j => jobMatches(j), pin: j => pinState(j), link: boardLink, diff: j => diffText(j.result && j.result.diff), tests: j => testsText(j.tests),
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
    reduced: () => REDUCED,
    refresh() { forceFresh = true; pollJobs(); },
    openJob(id) { if (jobsById.has(id)) select(id); },
    flag: name => hashFlags.get(String(name)) || '',
    // read-only: where each character stands now (for m-hover). place: desk | stale | help | guard | shelf; box: the rectangle of a box on the shelf
    characters: () => Array.from(chars.values()).map(c => ({ id: c.id, x: c.x, y: c.y, place: c.place, home: c.slot && !c.slot.h ? { x: c.slot.x, y: c.slot.y } : null, seated: !!(c.slot && c.slot.desk && !c.walking && !c.leaving), walking: !!c.walking, waiting: c.place !== placeOf(c.job),
      box: c.boxed ? { x: c.slot.x - c.slot.w / 2, y: c.slot.y - c.slot.h / 2, w: c.slot.w, h: c.slot.h } : null })),
    desks: () => SLOTS.filter(s => s.desk && s.occ).map(s => ({ pool: s.pool, x: s.x, y: s.y, w: s.w, job: s.occ })),   // read-only: the desks in use (a desk exists only while a running job sits at it) and the job id at each
    places: () => Object.keys(ROOMS).map(k => ({ name: k, x: ROOMS[k][0], y: ROOMS[k][1], w: ROOMS[k][2], h: ROOMS[k][3], jobs: SLOTS.filter(s => s.pool === k && s.occ).length })),   // read-only: the zones of the floor (the old `rooms` name is not part of the module API)
    labels: () => LABELS.concat(FIXED_RECTS, SIGNS.map(s => s.rect)).map(r => ({ x: r.x, y: r.y, w: r.w, h: r.h, kind: r.kind || 'sign' })),   // read-only: the rectangles of plates, icons, interns and signs now on screen (a bubble keeps clear of them)
    debug: topic => DEBUG_TOPICS.has(String(topic).toLowerCase()),
    rect: (x, y, w, h, c) => R(x, y, w, h, c),   // a rectangle snapped to device pixels, like the office draws its own
    text: (str, x, y, c, size, align) => T(String(str), x, y, c, size, align),
  });
}
function runInit(mod) {
  if (mod.state !== 'new') return;
  if (OFF_MODULES.has(mod.name)) { mod.state = 'off'; return; }   // #off=name in the address
  mod.state = 'ok';
  mod.api = makeApi(mod);
  guard(mod, 'init', () => { if (typeof mod.def.init === 'function') mod.def.init(mod.api); });
}
window.nsOffice = Object.freeze({
  version: 1,
  register(def) {
    if (!def || typeof def.name !== 'string' || !MODULE_NAME.test(def.name)) { console.error('Nightshift office: register needs a name like "my-module"'); return false; }
    if (modules.some(m => m.name === def.name)) { console.error('Nightshift office: the module "' + def.name + '" is already registered'); return false; }
    const mod = { name: def.name, def, state: 'new', error: null, styles: [] };
    modules.push(mod);
    if (modulesBooted) runInit(mod);   // a script that loads after the first poll started
    return true;
  },
  modules() { return modules.map(m => ({ name: m.name, state: m.state, error: m.error })); },
  api(name) { const m = modules.find(x => x.name === name); return m && m.state === 'ok' ? m.api : null; },   // for tests and debugging
});
/* ------------------------------------------------------------ high contrast (a toggle in the More menu) */
function applyContrast() {
  const on = prefs.get('contrast', false) === true;
  document.documentElement.classList.toggle('ns-contrast', on);
  const b = $('bContrast'); b.textContent = 'High contrast (' + (on ? 'on' : 'off') + ')'; b.setAttribute('aria-checked', on ? 'true' : 'false');
}
applyContrast();
$('bContrast').addEventListener('click', () => { prefs.set('contrast', prefs.get('contrast', false) !== true); applyContrast(); });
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
if (window.__nsTest) window.__nsTest({ api, copy, jobMatches, filters, notifyChanges, setNotify, say });   // test hook: a no-op in the browser
})();
