// Runs office.js in Node against a small hand-written DOM stub and prints what it did as JSON.
// Used by test_office_static.py. No dependencies. Usage: node office_js_harness.js <path to office.js>
'use strict';
const fs = require('fs');
const vm = require('vm');

function stub(over) {
  const own = Object.assign({ style: { setProperty() {}, removeProperty() {} }, dataset: {}, children: [], childNodes: [], firstChild: null, value: '', textContent: '',
    hidden: false, classList: { add() {}, remove() {}, toggle() {}, contains: () => false }, width: 800, height: 480,
    clientWidth: 800, clientHeight: 480, offsetWidth: 800, offsetHeight: 480 }, over || {});
  const fn = function () { return stub(); };
  return new Proxy(fn, {
    get(_, k) {
      if (k in own) return own[k];
      if (k === Symbol.toPrimitive) return () => 0;
      if (k === 'then') return undefined;
      if (['querySelector', 'closest', 'getContext', 'cloneNode'].includes(k)) return () => stub();
      if (['querySelectorAll', 'getElementsByClassName'].includes(k)) return () => [];
      if (k === 'getBoundingClientRect') return () => ({ left: 0, top: 0, right: 800, bottom: 480, width: 800, height: 480 });
      return () => stub();
    },
    set(_, k, v) { own[k] = v; return true; },
    apply() { return stub(); },
  });
}

function load(src, env) {
  const els = {};
  const timers = [];
  const events = [];
  const doc = {
    currentScript: null, hidden: false, title: '', body: stub(), head: stub(), documentElement: stub(),
    hasFocus: () => env.focused !== false,
    getElementById: id => els[id] || (els[id] = stub()),
    querySelector: sel => (String(sel).startsWith('meta') ? { content: 'tok' } : stub()), querySelectorAll: () => [],
    createElement: tag => stub({ tag }), createTextNode: t => stub({ textContent: t }),
    addEventListener() {},
    execCommand: cmd => { events.push('execCommand:' + cmd); if (env.execThrows) throw new Error('no'); return env.execOk !== false; },
  };
  const store = {};
  const win = {
    document: doc, history: { replaceState() {} }, location: { search: '', pathname: '/', hash: '' },
    matchMedia: () => ({ matches: false, addEventListener() {} }), addEventListener() {}, devicePixelRatio: 1,
    innerWidth: 1280, innerHeight: 800,
  };
  if (env.notification) {
    win.Notification = function (title, opts) { events.push({ notification: title, opts }); };
    win.Notification.permission = env.notification;
    win.Notification.requestPermission = () => Promise.resolve(env.notification);
  }
  const nav = {};
  if (env.clipboard) nav.clipboard = { writeText: t => { events.push('writeText:' + t); return env.clipboard === 'reject' ? Promise.reject(new Error('denied')) : Promise.resolve(); } };
  const local = {
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { if (env.storageThrows) throw new Error('blocked'); store[k] = v; },
  };
  const ctx = Object.assign(win, {
    window: win, navigator: nav, localStorage: local, URLSearchParams, AbortSignal, Promise, Map, Set, Math, JSON, Date, Error,
    fetch: env.fetch, console, performance, getComputedStyle: () => stub({ paddingLeft: '0', paddingRight: '0' }),
    setTimeout: (f, ms) => { timers.push([f, ms]); return timers.length; }, clearTimeout() {},
    setInterval: () => 1, clearInterval() {}, requestAnimationFrame: () => 1, cancelAnimationFrame() {},
  });
  ctx.self = ctx;
  let hook = null;
  win.__nsTest = h => { hook = h; };
  vm.createContext(ctx);
  vm.runInContext(src, ctx, { filename: 'office.js' });
  return { hook, els, events, timers, store };
}

const src = fs.readFileSync(process.argv[2], 'utf8');
const out = {};
const response = (status, body, bad) => ({ ok: status < 400, status, json: () => (bad ? Promise.reject(new SyntaxError('x')) : Promise.resolve(body)) });
const idle = () => new Promise(() => {});   // the page's first poll never ends: scenarios call the hooks themselves

async function attempt(promise) {
  try { return { ok: await promise }; } catch (e) { return { error: e.message }; }
}

(async () => {
  const jobPath = '/api/jobs/j20260101-000000-abcd/log?offset=0';
  const bodies = {
    forbidden: response(403, { error: 'x'.repeat(400) }),
    short: response(403, { error: 'Your AWS login has expired.' }),
    html502: response(502, null, true),
    emptyError: response(500, { error: '' }),
    ok: response(200, { a: 1 }),
  };
  let next = 'ok';
  const fetchStub = () => (next === 'idle' ? idle() : Promise.resolve(bodies[next]));
  let page = load(src, { fetch: fetchStub });
  next = 'idle';
  out.api = {};
  for (const name of ['forbidden', 'short', 'html502', 'emptyError', 'ok']) {
    next = name;
    out.api[name] = await attempt(page.hook.api(name === 'html502' ? jobPath : '/api/jobs?limit=5'));
  }

  // filters
  const f = page.hook.filters;
  const jobs = [
    { id: 'j20260101-000000-aaaa', role: 'dev', state: 'running', summary: 'Fix the Invoice bug', branch: 'agent/x', repo: 'a/b', batch: 'fan 1' },
    { id: 'j20260101-000001-bbbb', role: 'qa', state: 'finished', exit_code: 0, summary: 'tests', repo: 'c/d' },
  ];
  const matches = () => jobs.map(j => page.hook.jobMatches(j));
  out.filters = {};
  out.filters.none = matches();
  f.role = 'qa'; out.filters.role = matches(); f.role = '';
  f.text = 'INVOICE'; out.filters.text = matches(); f.text = '';
  f.repo = 'c/d'; out.filters.repo = matches(); f.repo = '';
  f.batch = 'fan 1'; out.filters.batch = matches();
  f.batch = '(no batch)'; out.filters.noBatch = matches(); f.batch = '';

  // clipboard
  const copyEvents = async env => {
    const p = load(src, Object.assign({ fetch: idle }, env));
    p.hook.copy('hello', 'lbl');
    await new Promise(r => setImmediate(r));
    return { events: p.events, info: p.els.copyInfo ? p.els.copyInfo.textContent : null };
  };
  out.copy = {
    noClipboard: await copyEvents({}),
    clipboardOk: await copyEvents({ clipboard: 'ok' }),
    clipboardRejects: await copyEvents({ clipboard: 'reject' }),
    execFails: await copyEvents({ execOk: false }),
    execThrows: await copyEvents({ execThrows: true }),
  };

  // notifications
  const job = state => ({ id: 'j20260101-000000-abcd', role: 'dev', state, exit_code: state === 'finished' ? 0 : null, summary: 'secret prompt' });
  const notified = async (env, before, after) => {
    const p = load(src, Object.assign({ fetch: idle }, env));
    p.hook.setNotify(true);
    p.hook.notifyChanges([job(before)]);
    p.hook.notifyChanges([job(after)]);
    return p.events.filter(e => e.notification);
  };
  out.notify = {
    granted: await notified({ notification: 'granted', focused: false }, 'running', 'finished'),
    focused: await notified({ notification: 'granted', focused: true }, 'running', 'finished'),
    denied: await notified({ notification: 'denied', focused: false }, 'running', 'finished'),
    unsupported: await notified({ focused: false }, 'running', 'finished'),
  };
  const blocked = load(src, { fetch: idle, notification: 'denied', storageThrows: true });
  blocked.hook.setNotify(true);   // a throwing localStorage must not break the page
  out.storageThrows = 'ok';
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
