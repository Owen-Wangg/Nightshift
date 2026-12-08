// kr-order: 230
'use strict';
// kr office module "elevator": one floor per AgentCore session, in the bottom room of the second annex column.
// The sessions come from /api/session (the sessions kr recorded on this machine; AWS is not asked), newest use first, at most six
// floors on the panel. A job that starts or ends on a session other than the current one rides the car to that floor (job_sessions
// of /api/session says which session ran which job; a job kr has no record of rides nowhere). A click lists the sessions, whether
// each is probably alive, and the command that stops it. The panel only copies that command: the office never runs anything.
// Session ids and job text are untrusted: they reach the page only as canvas text (cleaned) or through api.el (textContent).
(function () {
  const ROOM = 'elevator', MAX_FLOORS = 6, SPEED = 5, MAX_RIDES = 6;
  const SAFE_ID = /^[A-Za-z0-9._:\/-]{8,200}$/;   // the id goes into a command the user pastes: only plain characters
  let api = null, room = null, region = null, visible = true, observer = null;
  const st = { floors: [], idleTimeout: null, jobSessions: {}, pos: 0, target: 0, last: null, ride: null, rides: [], arrivedAt: null, placed: false };

  const clean = s => String(s).replace(/[^A-Za-z0-9._:\/-]/g, '?');
  const shortId = s => clean(s).slice(0, 8);
  function fmtDur(s) {
    if (typeof s !== 'number' || !isFinite(s) || s < 0) return '?';
    s = Math.round(s);
    if (s < 90) return s + 's';
    if (s < 5400) return Math.round(s / 60) + 'm';
    return Math.floor(s / 3600) + 'h' + (Math.round((s % 3600) / 60) ? String(Math.round((s % 3600) / 60)).padStart(2, '0') + 'm' : '');
  }
  const stopCommand = id => (SAFE_ID.test(id) ? 'kr stop --session ' + id : null);

  /* ---- data: pure functions of /api/session */
  function readSession() {
    const d = api.session();
    const rows = d && Array.isArray(d.sessions) ? d.sessions.filter(s => s && typeof s.id === 'string' && s.id) : [];
    st.floors = rows.slice(0, MAX_FLOORS + 94).map(s => ({
      id: s.id, alive: s.probably_alive === true, current: s.current === true, mode: typeof s.mode === 'string' ? s.mode.slice(0, 8) : null,
      idle: typeof s.idle_seconds === 'number' ? s.idle_seconds : null, age: typeof s.age_seconds === 'number' ? s.age_seconds : null,
    }));
    st.idleTimeout = d && typeof d.idle_timeout === 'number' ? d.idle_timeout : null;
    const m = d && d.job_sessions && typeof d.job_sessions === 'object' ? d.job_sessions : {};
    st.jobSessions = {};
    Object.keys(m).forEach(k => { if (typeof m[k] === 'string') st.jobSessions[k] = m[k]; });
    if (!st.placed && shown() > 0) { st.placed = true; st.pos = st.target = restIndex(); }
    if (st.target > shown() - 1) st.target = Math.max(0, shown() - 1);
    if (st.pos > shown() - 1) st.pos = Math.max(0, shown() - 1);
  }
  // the newest session is the top floor; the oldest shown one is floor 1
  const shown = () => Math.min(MAX_FLOORS, st.floors.length);
  const floorLabel = i => 'F' + (shown() - i);
  function jobsOn(id) {
    let running = 0, loaded = 0;
    api.jobs().forEach(j => { if (st.jobSessions[j.id] === id) { loaded++; if (j.state === 'running') running++; } });
    return { running, loaded };
  }
  function currentId() { const c = st.floors.find(f => f.current); return c ? c.id : null; }
  function restIndex() { const i = st.floors.findIndex(f => f.current); return i >= 0 && i < shown() ? i : 0; }

  // /api/session is read after the jobs of a poll, so a job that just started may only be known to the next reply: wait up to 15 seconds
  const pending = [];
  function onJobEvent(e, verb) {
    if (e.initial || !e.job) return;
    readSession();
    if (!st.jobSessions[e.job.id]) { pending.push({ job: { id: e.job.id, short: e.job.short, role: e.job.role }, verb, until: api.now() + 15000 }); return; }
    ride(e.job, verb);
  }
  function settle() {
    for (let k = pending.length - 1; k >= 0; k--) {
      const p = pending[k];
      if (st.jobSessions[p.job.id]) { pending.splice(k, 1); ride(p.job, p.verb); } else if (api.now() > p.until) pending.splice(k, 1);
    }
  }
  function ride(job, verb) {
    const sid = st.jobSessions[job.id];
    if (!sid || sid === currentId()) return;
    const i = st.floors.findIndex(f => f.id === sid);
    if (i < 0 || i >= shown()) return;
    const role = api.theme.roles[job.role] ? job.role : 'dev';
    st.ride = { role, from: Math.round(st.pos), to: i };
    st.target = i; st.arrivedAt = null;
    st.rides.unshift({ short: clean(job.short || String(job.id).slice(-4)), verb, floor: shown() - i, role });
    st.rides.length = Math.min(st.rides.length, MAX_RIDES);
    if (api.reduced() || api.flag('still') === '1') { st.pos = i; }
    region.update({ label: label() });
  }
  function label() {
    const alive = st.floors.filter(f => f.alive).length;
    return 'Elevator: ' + st.floors.length + (st.floors.length === 1 ? ' session' : ' sessions') + ', ' + alive + ' probably alive. Click to list them and copy the stop command';
  }

  /* ---- drawing */
  let settledAt = 0;
  function drawRoom(ctx, t) {
    if (pending.length && api.now() - settledAt > 700) { settledAt = api.now(); readSession(); settle(); }   // a quick look for the session of a new job
    const th = api.theme, x0 = room.x, y0 = room.y, n = shown(), rows = Math.max(3, n), RH = Math.min(24, Math.floor(90 / rows));   // the floors fill the shaft: 90 px high at most
    api.rect(x0, y0, room.w, 18, th.wall); api.rect(x0, y0 + 18, room.w, 2, th.wallDark);
    api.text('ELEVATOR', x0 + 6, y0 + 7, th.accent, 5, 'left');
    api.text(st.floors.length + (st.floors.length === 1 ? ' FLOOR' : ' FLOORS'), x0 + room.w - 8, y0 + 7, th.muted, 5, 'right');
    const sx = x0 + 8, sy = y0 + 22, sw = 60;
    api.rect(sx - 2, sy - 2, sw + 4, rows * RH + 4, th.wallDark); api.rect(sx, sy, sw, rows * RH, th.panel);
    for (let i = 1; i < rows; i++) api.rect(sx, sy + i * RH, sw, 1, th.panelEdge);
    // the car, moving toward its floor
    const still = api.reduced() || api.flag('still') === '1';
    if (st.last !== null && !still && t > st.last) {
      const step = (t - st.last) * SPEED, d = st.target - st.pos;
      st.pos = Math.abs(d) <= step ? st.target : st.pos + Math.sign(d) * step;
    } else if (still) st.pos = st.target;
    st.last = t;
    if (st.pos === st.target && st.ride && st.arrivedAt === null) st.arrivedAt = t;
    if (st.ride && st.arrivedAt !== null && t - st.arrivedAt > 2 && !still) { st.ride = null; st.target = restIndex(); }
    const cy = Math.round(sy + st.pos * RH);
    api.rect(sx + 29, sy, 2, Math.max(0, cy - sy), th.metal);   // the cable
    api.rect(sx + 4, cy + 1, sw - 8, RH - 2, th.metal);
    api.rect(sx + 6, cy + 3, sw - 12, RH - 6, th.glass);
    api.rect(sx + 29, cy + 3, 2, RH - 6, th.metal);   // the doors meet
    if (st.ride && n > 0) {
      const rx = sx + 33, ry = cy + Math.max(1, (RH >> 1) - 4);
      api.rect(rx, ry, 3, 3, th.accent); api.rect(rx - 1, ry + 3, 5, 5, th.roles[st.ride.role] || th.info);
    }
    if (n === 0) api.text('no sessions', sx + sw / 2, sy + RH + 4, th.muted, 5, 'center');
    // the floor panel: one lamp per session
    const px = x0 + 76;
    for (let i = 0; i < n; i++) {
      const f = st.floors[i], ry = sy + i * RH, here = Math.round(st.pos) === i;
      api.rect(px, ry + 1, room.w - 76 - 8, RH - 2, here ? th.panelEdge : th.panel);
      api.rect(px + 3, ry + (RH >> 1) - 2, 5, 5, f.alive ? th.good : th.stale);
      if (st.target === i && st.pos !== i) api.rect(px + 2, ry + (RH >> 1) - 3, 7, 7, th.accent);
      api.text(floorLabel(i), px + 12, ry + (RH >> 1) - 3, th.paper, 5, 'left');
      api.text(shortId(f.id), px + 28, ry + (RH >> 1) - 3, f.current ? th.accent : th.muted, 5, 'left');
      api.text(f.current ? 'NOW' : (f.alive ? 'UP' : 'END'), x0 + room.w - 12, ry + (RH >> 1) - 3, f.alive ? th.good : th.stale, 5, 'right');
    }
    if (st.floors.length > n) api.text('+' + (st.floors.length - n) + ' more', px + 4, sy + n * RH + 3, th.muted, 5, 'left');
  }

  /* ---- panel */
  function openPanel() {
    readSession();
    const mk = (tag, props, kids) => api.el(tag, props, kids);
    api.panel.open({
      title: 'Elevator: AgentCore sessions',
      build(el) {
        const note = mk('p', { className: 'kre-note', text: 'These are the sessions kr recorded on this machine. "Probably alive" is an estimate: kr did not ask AWS. A session counts as probably alive when it was used less than the idle timeout ago'
          + (st.idleTimeout ? ' (' + fmtDur(st.idleTimeout) + ')' : '') + ' and started less than 8 hours ago. The office only copies the command; run it yourself.' });
        el.appendChild(note);
        const copyNote = mk('p', { className: 'kre-note', 'aria-live': 'polite', text: '' });
        const copyText = text => {
          const ok = () => { copyNote.textContent = 'copied: ' + text; };
          const fail = () => { copyNote.textContent = 'could not copy: select the command and copy it'; };
          const fallback = () => {
            const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
            document.body.appendChild(ta); ta.select();
            let done = false; try { done = document.execCommand('copy'); } catch (err) { done = false; }
            document.body.removeChild(ta); (done ? ok : fail)();
          };
          if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, fallback); else fallback();
        };
        const list = mk('ul', { className: 'kre-list' });
        st.floors.forEach((f, i) => {
          const cmd = stopCommand(f.id), jobs = jobsOn(f.id);
          const kids = [mk('div', { className: 'kre-head' }, [
            mk('strong', { text: (i < shown() ? 'Floor ' + (shown() - i) : 'Not on the panel') + (f.current ? ' (current session)' : '') }),
            mk('span', { className: f.alive ? 'kre-up' : 'kre-end', text: f.alive ? 'probably alive' : 'probably ended' })]),
            mk('div', { className: 'kre-id', text: clean(f.id) }),
            mk('div', { className: 'kre-note', text: [f.mode ? 'mode ' + f.mode : null, 'idle ' + fmtDur(f.idle), 'up ' + fmtDur(f.age),
              jobs.loaded ? jobs.running + ' running of ' + jobs.loaded + ' loaded jobs' : 'no loaded jobs known'].filter(Boolean).join(', ') })];
          if (cmd) {
            kids.push(mk('code', { className: 'kre-cmd', text: cmd }));
            kids.push(mk('button', { type: 'button', text: 'Copy stop command', 'aria-label': 'Copy the stop command for the session ending ' + shortId(f.id).slice(-8),
              on: { click() { copyText(cmd); } } }));
          } else kids.push(mk('div', { className: 'kre-note', text: 'The session id has unusual characters: no command is offered.' }));
          list.appendChild(mk('li', {}, kids));
        });
        if (!st.floors.length) list.appendChild(mk('li', {}, [mk('div', { className: 'kre-note', text: 'kr has no recorded session on this machine.' })]));
        el.appendChild(list);
        el.appendChild(copyNote);
        if (st.rides.length) {
          el.appendChild(mk('h3', { className: 'kre-h', text: 'Recent rides' }));
          el.appendChild(mk('ul', { className: 'kre-list' }, st.rides.map(r => mk('li', {}, [mk('div', { className: 'kre-note', text: 'job ' + r.short + ' ' + r.verb + ' on floor ' + r.floor + ' (' + r.role + ')' })]))));
        }
      },
    });
  }

  krOffice.register({
    name: 'elevator',
    init(a) {
      api = a; room = api.rooms.get(ROOM);
      if (api.demo && api.demo.active) api.demo.want('elevator');
      api.css('.kre-list{list-style:none;margin:0;padding:0;display:grid;gap:8px}.kre-list li{border:1px solid #3d3247;padding:8px;display:grid;gap:4px}' +
        '.kre-head{display:flex;justify-content:space-between;gap:8px}.kre-up{color:#3cb371}.kre-end{color:#8a8a92}.kre-id,.kre-cmd{overflow-wrap:anywhere;font-family:monospace}' +
        '.kre-note{opacity:.8;font-size:.9em;overflow-wrap:anywhere}.kre-h{margin:10px 0 4px;font-size:1em}');
      region = api.regions.add({ id: 'elevator', x: room.x, y: room.y, w: room.w, h: room.h, cursor: 'pointer', label: 'Elevator: sessions', onClick: openPanel });
      readSession();
      api.on('tick', () => { readSession(); settle(); region.update({ label: label() }); });
      api.on('session:up', readSession); api.on('session:down', readSession);
      api.on('job:new', e => onJobEvent(e, 'started'));
      api.on('job:finished', e => onJobEvent(e, 'finished'));
      api.on('job:failed', e => onJobEvent(e, 'failed'));
      const cv = typeof document !== 'undefined' && document.getElementById('cv');
      if (cv && typeof IntersectionObserver === 'function') {
        observer = new IntersectionObserver(es => { es.forEach(en => { visible = en.isIntersecting; }); });
        observer.observe(cv);
      }
    },
    drawBehind(ctx, t) {
      if (!room || !visible || (typeof document !== 'undefined' && document.hidden)) return;
      drawRoom(ctx, t);
    },
    drawFront(ctx, t, a) {
      if (a.debug('rooms') && room) {
        ctx.save();
        ctx.globalAlpha = 0.5; ctx.strokeStyle = a.theme.accent; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        ctx.strokeRect(room.x + 0.5, room.y + 0.5, room.w - 1, room.h - 1);
        ctx.restore();
        a.text(ROOM + ' (elevator)', room.x + 4, room.y + 7, a.theme.accent, 5, 'left');
      }
    },
  });
})();
