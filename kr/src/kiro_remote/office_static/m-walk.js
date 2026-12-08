// kr-order: 170
'use strict';
// kr office module "walk": a running agent walks to the room that matches what it does, stays a few seconds and walks back.
// Running tests goes to the QA lab, a git push to the mail room, a guard block to the guard wall (the gallery) and a web
// search to the library. The kind comes from data the page already has: the state, the exit code (6 = the guard) and
// last_tool, the last "[tool]" line of the log that /api/jobs carries (a text of at most 160 characters).
// The routes follow fixed walkways: down the gaps between the desk columns, along the corridor at y 184, through the
// library door (x 586..590), up the middle of the library and out through a doorway that this module opens in the east
// wall (x 796..800, y 214..238) into the annex, where the gap between the rows of rooms (y 253) leads to the mail room and
// the gallery. At most three walk at once, the others wait. Nothing is drawn from job text: the text is only matched
// against patterns. Reduced motion and #still=1 skip the walks. The pref "walk" (default on) switches it off.
(function () {
  const NAME = 'walk', PREF = 'walk';
  const MAX_WALKERS = 3, MAX_QUEUE = 8, STAY_MS = 6000, COOLDOWN_MS = 45000, SPEED = 85, MATCH_CHARS = 200;
  // the spine of the walkways, from the corridor above the dev desks to the annex
  const SPINE = [[517, 184], [517, 266], [596, 266], [604, 274], [697, 274], [697, 226], [798, 226], [806, 253]];
  const SPINE_AT = { dev: 0, hot: 0, ceo: 0, board: 0, qa: 0, research: 5, ops: 4 };
  const STOPS = {   // where an errand ends: three places side by side, so walkers do not stand on each other
    qa: [[530, 172], [552, 172], [572, 172]],
    library: [[684, 226], [700, 226], [714, 226]],
    mail: [[1148, 250], [1090, 250], [1052, 250]],   // under the mail room, where its floor is empty (no sign, tray or icon)
    guard: [[1148, 259], [1090, 259], [1052, 259]],  // the same places a little lower, at the top edge of the gallery
  };
  const SPINE_END = { qa: 0, library: 5, mail: 7, guard: 7 };   // the spine node an errand leaves the spine at
  const KIND_ROOM = { test: 'qa', research: 'library', push: 'mail', guard: 'guard' };
  const RE_PUSH = /\bgit\s+push\b/;
  const RE_TEST = /\b(pytest|unittest|tox|nox|jest|vitest|mocha|rspec|phpunit|bats)\b|\b(npm|yarn|pnpm)\s+(run\s+)?test\b|\b(go|cargo|mvn|gradle|make)\s+test\b/;
  const RE_RESEARCH = /\bweb[ _-]?(search|fetch)\b|\bcurl\b|\bsearch(ing)?\b|\bgrep\b/;

  // what a job is doing: 'guard', 'push', 'test', 'research' or ''. Only running jobs (and a job that ended with exit 6) count.
  function kindOf(j) {
    if (!j || typeof j !== 'object') return '';
    if (j.state === 'finished') return j.exit_code === 6 ? 'guard' : '';
    if (j.state !== 'running') return '';
    if (j.activity === 'blocked') return 'guard';
    let text = typeof j.last_tool === 'string' ? j.last_tool : (typeof j.last_line === 'string' && j.last_line.startsWith('[tool]') ? j.last_line : '');
    text = text.slice(0, MATCH_CHARS).toLowerCase();
    if (!text) return '';
    if (RE_PUSH.test(text)) return 'push';
    if (RE_TEST.test(text)) return 'test';
    if (RE_RESEARCH.test(text)) return 'research';
    return '';
  }

  // the way from a desk to the stop: a list of [x, y] points, each reached by a straight walk (the way back is the same list reversed)
  function entry(pool, sx, sy) {
    if (pool === 'dev' || pool === 'hot') { const lane = sx + 51; return [[lane, sy - 4], [lane, 184]]; }
    if (pool === 'ceo') return [[125, sy], [125, 184]];
    if (pool === 'board') return [[sx + 19, sy + 6], [sx + 19, 184]];
    if (pool === 'qa') { const lane = sx === 546 ? 505 : sx + 41; return [[lane, sy], [lane, 172]]; }
    if (pool === 'research') return [[697, sy - 4]];
    if (pool === 'ops') return [[697, sy - 4]];
    return null;
  }
  function plan(pool, sx, sy, room, k) {
    const stops = STOPS[room], from = SPINE_AT[pool], pts = entry(pool, sx, sy);
    if (!stops || from === undefined || !pts) return null;
    const stop = stops[Math.max(0, k | 0) % stops.length];
    if (room === 'qa' && pool === 'qa') return pts.concat([[stop[0], 172]]);
    if (pool === 'qa') pts.push([517, 172]);   // along the lab's front to the corridor
    const out = pts.slice(), to = SPINE_END[room];
    const step = from <= to ? 1 : -1;
    for (let i = from; ; i += step) {
      out.push(SPINE[i]);
      if (i === to) break;
    }
    if (room === 'qa') out.push([517, 172]);
    out.push(stop);
    // drop repeated points
    return out.filter((p, i) => i === 0 || p[0] !== out[i - 1][0] || p[1] !== out[i - 1][1]);
  }

  let driver = null, stateOf = null;
  krOffice.register({
    name: NAME,
    kindOf, plan, state: () => (stateOf ? stateOf() : null),
    init(api) {
      const walkers = new Map();   // job id -> { room, route, at, phase, until, k }
      const queue = [];            // { id, room }
      const seen = new Map();      // job id -> the last errand key started for it
      const cool = new Map();      // job id -> ms until which it does not go again
      const on = () => api.prefs.get(PREF, true) !== false && !api.reduced() && !api.flag('still');

      function annex(room) { return room === 'mail' || room === 'guard' ? 'annex' : room; }
  function poolAt(x, y) {
        const d = api.desks().find(s => s.x === x && s.y === y);
        return d ? d.pool : null;
      }
      function scan() {
        if (!on()) return;
        const now = api.now();
        api.jobs().forEach(j => {
          const kind = kindOf(j), room = KIND_ROOM[kind];
          if (!room || walkers.has(j.id) || queue.some(q => q.id === j.id) || (cool.get(j.id) || 0) > now) return;
          const key = kind + ':' + (typeof j.last_tool === 'string' ? j.last_tool : '') + ':' + j.state;
          if (seen.get(j.id) === key) return;
          if (queue.length >= MAX_QUEUE) return;
          seen.set(j.id, key);
          queue.push({ id: j.id, room });
        });
        if (seen.size > 400) seen.clear();
        if (cool.size > 400) cool.clear();
      }
      function start() {
        while (walkers.size < MAX_WALKERS && queue.length) {
          const q = queue.shift(), me = api.chars.list().find(c => c.id === q.id);
          if (!me || me.leaving || me.away || me.walking || me.seatX === null) continue;
          const pool = poolAt(me.seatX, me.seatY);
          const used = new Set(); walkers.forEach(w => { if (annex(w.room) === annex(q.room)) used.add(w.k); });   // the annex rooms share their places
          let k = 0; while (used.has(k)) k++;
          const route = pool && plan(pool, me.seatX, me.seatY, q.room, k);
          if (!route) continue;
          if (!api.chars.move(q.id, route[0][0], route[0][1], SPEED)) continue;
          walkers.set(q.id, { room: q.room, route, at: 0, phase: 'out', until: 0, k });
        }
      }
      function finish(id) {
        api.chars.home(id);
        const w = walkers.get(id);
        if (w) w.phase = 'home';   // still counts as a walker until it sits down
        cool.set(id, api.now() + COOLDOWN_MS);
      }
      function drive() {
        if (!on()) {   // reduced motion or a preference turned on late: everybody goes home and the queue is dropped
          queue.length = 0;
          const list = api.chars.list();
          Array.from(walkers.entries()).forEach(([id, w]) => {
            if (w.phase !== 'home') finish(id);
            const c = list.find(x => x.id === id);
            if (!c || !c.away) walkers.delete(id);
          });
          return;
        }
        start();
        const list = api.chars.list(), now = api.now();
        Array.from(walkers.entries()).forEach(([id, w]) => {
          const c = list.find(x => x.id === id);
          if (!c || c.leaving) { walkers.delete(id); return; }   // the job left: the office sends it out the door
          if (w.phase === 'home') { if (!c.away) walkers.delete(id); return; }
          if (w.phase === 'stay') {
            if (now < w.until) return;
            w.phase = 'back'; w.at = w.route.length - 1;   // the next arrival check sees the stop reached and steps back
            return;
          }
          const p = w.route[w.at];
          if (c.x !== p[0] || c.y !== p[1]) return;   // still on the way
          if (w.phase === 'out') {
            if (w.at >= w.route.length - 1) { w.phase = 'stay'; w.until = now + STAY_MS; return; }
            w.at++;
          } else {
            if (w.at <= 0) { finish(id); return; }
            w.at--;
          }
          api.chars.move(id, w.route[w.at][0], w.route[w.at][1], SPEED);
        });
      }
      api.on('tick', scan);
      api.on('job:running', scan);
      driver = drive; stateOf = () => ({ walkers: Array.from(walkers.entries()).map(([id, w]) => ({ id, room: w.room, phase: w.phase })), queue: queue.slice() });
    },
    drawBehind(ctx, t, api) {
      if (api.prefs.get(PREF, true) === false) return;
      // the doorway in the east wall of the office, between the library and the annex
      const th = api.theme;
      api.rect(796, 214, 4, 24, th.wallDark);
      api.rect(796, 216, 4, 20, th.floor);
      api.rect(796, 235, 4, 1, th.floorDark);
      if (driver) driver();
    },
    drawFront(ctx, t, api) {
      if (!api.debug('rooms')) return;
      ctx.save();
      ctx.globalAlpha = 0.5; ctx.strokeStyle = api.theme.accent; ctx.lineWidth = 1; ctx.setLineDash([2, 3]);
      ctx.beginPath(); SPINE.forEach((p, i) => { if (i) ctx.lineTo(p[0] + 0.5, p[1] + 0.5); else ctx.moveTo(p[0] + 0.5, p[1] + 0.5); }); ctx.stroke();
      ctx.restore();
    },
  });
})();
