'use strict';
// Demo data for ns office (open the page with ?demo=1). Loaded only in demo mode.
(function () {
/* ------------------------------------------------------------ demo data */
const demoStart = Date.now() / 1000;
const GH = ['https:', '', 'github.com'].join('/');   // keeps the page free of literal URLs
// J(n, short, role, mode, repo, summary, state, exit, activity, tools, subagents, blocked, lines, extra)
// extra: { inferred: true, branch: 'agent/x', compare: true, pr: 12, batch: 'fan 4a1b2c', result: {...} }
const DEMO_TOOLS = ['Read src/orders/api.py', 'Edit tests/test_checkout.py', 'Bash: uv run pytest -q', 'Grep: def paginate', 'Write docs/notes.md'];
const J = (n, h, role, mode, repo, summary, state, exit, activity, tools, subs, blocked, lines, extra) => {
  const x = extra || {}, slug = repo || 'acme/shop';
  const links = { compare: null, pr: null };
  if (x.branch && x.compare) links.compare = GH + '/' + slug + '/compare/' + x.branch;
  if (x.branch && x.pr) links.pr = GH + '/' + slug + '/pull/' + x.pr;
  return { id: x.id || 'j20261203-2' + String(10 + n).padStart(2, '0') + '000-' + h, short: h, role, role_source: x.inferred ? 'inferred' : 'set',
    mode, repo, summary, state, exit_code: exit, started_at: '2026-12-03T22:' + String(10 + n) + ':00Z', activity, last_tool: x.tool !== undefined ? x.tool : (tools ? DEMO_TOOLS[n % DEMO_TOOLS.length] : null), tools, subagents: subs,
    blocked, lines, branch: x.branch || null, branch_source: x.branch ? 'log' : null, links, result: x.result || null,
    elapsed: state === 'finished' ? 240 + n * 37 : 90 + n * 61, elapsed_approx: false, beat_age: state === 'finished' ? null : 8 + n % 40,
    batch: x.batch || null, blocked_last: x.block || null, subagent_names: x.names || [], error_line: x.err || null,
    tests: x.tests || null, model: x.model || null, base: null, resume_of: x.resume || null };
};
/* ?demo=1&n=N: N generated jobs with a realistic mix of states (about 40 % running, 30 % done, 10 % failed, 10 % blocked, 10 % stale) so the layout can be judged at any size */
const N_PARAM = new URLSearchParams(location.search).get('n');
const DEMO_N = N_PARAM !== null && /^\d{1,3}$/.test(N_PARAM) ? Number(N_PARAM) : null;
const GEN_STATES = ['run', 'done', 'run', 'done', 'fail', 'run', 'block', 'done', 'run', 'stale'];
const GEN_ROLES = ['dev', 'dev', 'qa', 'dev', 'board', 'dev', 'research', 'dev', 'ops', 'dev', 'ceo', 'dev', 'dev', 'qa'];
const GEN_TASKS = ['Fix the flaky checkout test', 'Add pagination to the orders API', 'Migrate the settings page to new forms', 'Rotate the staging credentials',
  'Update the README quick start', 'Port the invoice export to the PDF library', 'Add a CloudWatch alarm for queue depth', 'Remove the unused feature flags',
  'Review the lint config change', 'Investigate why checkout latency doubled', 'Bump the lint config', 'Run the full test suite'];
const GEN_ACT = ['tool', 'thinking', 'tool', 'subagent', 'tool'];
function genJobs(n) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const st = GEN_STATES[(i * 3) % 10], role = GEN_ROLES[(i * 5 + 3) % GEN_ROLES.length] , sec = 80000 + i * 97;
    const hh = String(Math.floor(sec / 3600) % 24).padStart(2, '0'), mm = String(Math.floor(sec % 3600 / 60)).padStart(2, '0'), ss = String(sec % 60).padStart(2, '0');
    const h = ((i + 1) * 2654435761 >>> 0).toString(16).slice(0, 4).padStart(4, '0');
    const repo = ['acme/shop', 'acme/web', 'acme/infra'][i % 3], task = GEN_TASKS[i % GEN_TASKS.length];
    const ex = { id: 'j20261203-' + hh + mm + ss + '-' + h, inferred: i % 3 === 1 };
    let j;
    if (st === 'done') { Object.assign(ex, { branch: 'agent/demo-' + i, pr: i % 2 ? 40 + i : 0, compare: i % 4 !== 3 ? 1 : 0, tests: i % 5 === 3 ? null : { passed: 120 + i * 7, failed: i % 7 === 4 ? 2 : 0 } }); j = J(i, h, role, 'run', repo, task, 'finished', 0, 'done', 6 + i % 9, 0, 0, 14, ex); }
    else if (st === 'fail') { ex.err = 'error: the task failed'; j = J(i, h, role, 'run', repo, task, 'finished', [1, 5, 143, 124][i % 4], 'failed', 9, 0, 0, 16, ex); }
    else if (st === 'block') { ex.block = 'git push to main is not allowed'; j = J(i, h, role, 'run', repo, task, 'running', null, 'blocked', 7, 0, 2, 22, ex); }
    else if (st === 'stale') { j = J(i, h, role, 'run', repo, task, 'stale', null, 'tool', 4, 0, 0, 12, ex); j.beat_age = 5400; }
    else { const act = GEN_ACT[i % GEN_ACT.length]; j = J(i, h, role, 'run', repo, task, 'running', null, act, 8 + i % 20, act === 'subagent' ? 2 : 0, 0, 20 + i, ex); }
    j.started_at = '2026-12-03T' + hh + ':' + mm + ':' + ss + 'Z';
    out.push(j);
  }
  return out;
}
const DEMO_JOBS = DEMO_N !== null ? genJobs(DEMO_N) : (function () {
  return [
    J(1, '7fcd', 'dev', 'run', 'acme/shop', 'Fix the flaky checkout test and open a branch', 'running', null, 'tool', 14, 1, 0, 30, { branch: 'agent/fix-checkout-test', batch: 'fan 4a1b2c' }),
    J(2, 'a3e1', 'dev', 'run', 'acme/shop', 'Add pagination to the orders API', 'running', null, 'subagent', 22, 3, 0, 40, { branch: 'agent/orders-pagination', compare: 1, batch: 'fan 4a1b2c', names: ['explore the pagination helpers', 'write the tests'], model: 'claude-sonnet-4-5' }),
    J(3, '09bc', 'dev', 'run', 'acme/web', 'Migrate the settings page to the new form components', 'running', null, 'subagent', 31, 5, 0, 55, { inferred: true, batch: 'fan 4a1b2c' }),
    J(4, 'd4f2', 'dev', 'resume', 'acme/web', 'Continue: dark mode colours for charts', 'running', null, 'thinking', 3, 0, 0, 12, { inferred: true, resume: 'j20261203-221200-7fcd' }),
    J(5, '5b6a', 'dev', 'run', 'acme/infra', 'Rotate the staging credentials and push the change', 'running', null, 'blocked', 9, 0, 2, 25, { branch: 'agent/rotate-staging-creds', block: 'git push to main is not allowed' }),
    J(6, 'c8d0', 'ceo', 'run', 'acme/shop', 'Plan the release: split the work into 5 jobs and review them', 'running', null, 'thinking', 6, 0, 0, 20, { inferred: true, batch: 'flow release' }),
    J(7, '11ee', 'board', 'run', 'acme/shop', 'Review branch agent/orders-pagination against the task', 'running', null, 'tool', 8, 0, 0, 22, { inferred: true, batch: 'flow release' }),
    J(8, '22f0', 'board', 'run', 'acme/web', 'Judge the two competing form migrations', 'running', null, 'thinking', 2, 0, 0, 10),
    J(9, '33a9', 'board', 'run', 'acme/infra', 'Review the credential rotation diff', 'running', null, 'tool', 11, 0, 0, 28, { inferred: true }),
    J(10, '4410', 'qa', 'run', 'acme/shop', 'Run the full test suite and report failures', 'running', null, 'tool', 18, 0, 0, 33, { inferred: true }),
    J(11, '55b7', 'research', 'run', null, 'Compare three queue libraries for the worker', 'running', null, 'thinking', 7, 0, 0, 24),
    J(12, '66c3', 'ops', 'exec', null, 'kr-remote doctor --verbose', 'running', null, 'tool', 1, 0, 0, 9, { inferred: true }),
    J(13, '77d5', 'dev', 'run', 'acme/shop', 'Update the README quick start', 'finished', 0, 'done', 12, 0, 0, 18, { branch: 'agent/readme-quickstart', pr: 41, compare: 1,
      tests: { passed: 380, failed: 0 }, result: { status: 'clean', branch: null, head_branch: 'agent/readme-quickstart', reason: null,
      diff: { files: 2, added: 41, deleted: 6, commits: 3, subject: 'docs: Update the quick start' } } }),
    J(14, '88e8', 'dev', 'run', 'acme/web', 'Bump the lint config (tests failed)', 'finished', 1, 'failed', 10, 0, 1, 16, { branch: 'agent/bump-lint-config', compare: 1,
      tests: { passed: 40, failed: 2 }, err: 'error: lint config check failed (2 failures)', block: 'git config alias is not allowed' }),
    J(15, '99a0', 'ops', 'exec', null, 'df -h /workspace', 'finished', 0, 'done', 1, 0, 0, 5, { inferred: true }),
    J(16, 'aab1', 'board', 'run', 'acme/web', 'Review the lint config change', 'finished', 0, 'done', 6, 0, 0, 14),
    J(17, 'bb22', 'dev', 'run', 'acme/shop', 'Port the invoice export to the new PDF library', 'finished', 5, 'failed', 17, 0, 0, 20, { branch: 'agent/invoice-pdf-wip', compare: 1,
      result: { status: 'preserved', branch: 'agent/invoice-pdf-wip', head_branch: 'agent/invoice-pdf', reason: null,
        diff: { files: 5, added: 120, deleted: 30, commits: 3, subject: 'feat(invoice): Use the new PDF library' } } }),
    J(18, 'cc33', 'qa', 'run', 'acme/web', 'Verify the settings page migration in a browser', 'finished', 143, 'failed', 13, 0, 0, 19, { inferred: true }),
    J(19, 'dd44', 'dev', 'run', 'acme/infra', 'Add a CloudWatch alarm for the queue depth', 'finished', 0, 'done', 15, 0, 0, 21, { branch: 'agent/queue-alarm', pr: 17 }),
    J(20, 'ee55', 'research', 'run', 'acme/shop', 'Investigate why checkout latency doubled', 'finished', 130, 'failed', 9, 0, 0, 15, { inferred: true }),
    J(21, 'ff66', 'dev', 'run', 'acme/web', 'Remove the unused feature flags', 'running', null, 'tool', 5, 0, 0, 14, { branch: 'agent/remove-flags', pr: 52 }),
  ];
})();
/* moods (module events): tests that pass (a smile), repeated failures (a frown) and a job near its time limit (a drop on the temple) */
(function () {
  const by = h => DEMO_JOBS.find(j => j.short === h);
  if (by('ff66')) by('ff66').tests = { passed: 118, failed: 0 };
  if (by('d4f2')) by('d4f2').tests = { passed: 12, failed: 3 };
  if (by('55b7')) by('55b7').elapsed = 25400;
})();
/* ------------------------------------------------------------ extra fixtures, on request (api.demo.want(name) from a module, or krDemo.want(name))
   The plain ?demo=1 page keeps its 21 jobs. A module that needs more asks for a fixture:
     'jobs'     a finished and a failed job, a blocked one, a stale one, a batch that is nearly done and a resumed job
     'session'  one session that is probably still up
   krDemo.step() then applies the next change of a script (a job finishes, one fails, one is blocked, one goes stale,
   a job is resumed, a batch starts, a session ends and another starts), so every event of the page can be seen
   without AWS: the page sees each change at its next poll (krOffice api.refresh() reads at once). */
const FIXTURE_NAMES = ['jobs', 'session'];
const wanted = new Set();
const EXTRA_JOBS = [
  J(0, 'e1a1', 'dev', 'run', 'acme/shop', 'Add the invoice totals endpoint', 'finished', 0, 'done', 11, 0, 0, 16, { id: 'j20261203-231000-e1a1', batch: 'fan 9d8e7f', branch: 'agent/invoice-totals', pr: 60, compare: 1, tests: { passed: 52, failed: 0 } }),
  J(0, 'e2b2', 'dev', 'run', 'acme/shop', 'Add the invoice totals tests', 'finished', 0, 'done', 9, 0, 0, 14, { id: 'j20261203-231100-e2b2', batch: 'fan 9d8e7f', branch: 'agent/invoice-totals-tests' }),
  J(0, 'e3c3', 'dev', 'run', 'acme/shop', 'Document the invoice totals endpoint', 'running', null, 'tool', 5, 0, 0, 12, { id: 'j20261203-231200-e3c3', batch: 'fan 9d8e7f', branch: 'agent/invoice-totals-docs' }),
  J(0, 'e4d4', 'qa', 'run', 'acme/web', 'Run the end to end suite on the settings page', 'finished', 1, 'failed', 14, 0, 0, 22, { id: 'j20261203-231300-e4d4', err: 'error: 3 end to end tests failed' }),
  J(0, 'e5e5', 'dev', 'run', 'acme/infra', 'Open the production security group', 'running', null, 'blocked', 6, 0, 1, 18, { id: 'j20261203-231400-e5e5', block: 'aws ec2 authorize-security-group-ingress is not allowed' }),
  J(0, 'e6f6', 'ops', 'exec', null, 'tail -f /var/log/queue.log', 'stale', null, 'tool', 2, 0, 0, 8, { id: 'j20261203-231500-e6f6', inferred: true }),
  J(0, 'e7a7', 'dev', 'resume', 'acme/web', 'Continue: fix the three failing end to end tests', 'running', null, 'thinking', 3, 0, 0, 9, { id: 'j20261203-231600-e7a7', resume: 'j20261203-231300-e4d4' }),
];
EXTRA_JOBS.forEach((j, i) => { j.started_at = '2026-12-03T23:' + String(10 + i) + ':00Z'; if (j.state === 'stale') j.beat_age = 5400; });
const addedJobs = [];   // jobs a script step adds
const SESSIONS = [{ id: 's1'.padEnd(40, 'a'), probably_alive: true, idle_seconds: 120, current: true }];
const addedSessions = [];
function liveJobs() { return DEMO_JOBS.concat(wanted.has('jobs') ? EXTRA_JOBS : [], addedJobs); }
function byShort(h) { return liveJobs().find(j => j.short === h); }
function setJob(h, patch) { const j = byShort(h); if (j) Object.assign(j, patch); }
const STEPS = [
  () => setJob('e3c3', { state: 'finished', exit_code: 0, activity: 'done', beat_age: null }),   // job:finished, and batch:done
  () => setJob('7fcd', { state: 'finished', exit_code: 1, activity: 'failed', beat_age: null, error_line: 'error: the checkout test still fails' }),   // job:failed
  () => setJob('22f0', { activity: 'blocked', blocked: 1, blocked_last: 'git push to main is not allowed' }),   // job:blocked
  () => setJob('33a9', { state: 'stale', beat_age: 5400 }),   // job:stale
  () => addedJobs.push(J(0, 'e8b8', 'dev', 'resume', 'acme/shop', 'Continue: fix the checkout test', 'running', null, 'tool', 2, 0, 0, 6, { id: 'j20261203-232000-e8b8', resume: byShort('7fcd').id })),   // job:new, job:running, job:resumed
  () => { ['e9c9', 'eaa0'].forEach((h, i) => addedJobs.push(J(0, h, 'qa', 'run', 'acme/web', 'Check the new theme, part ' + (i + 1), 'running', null, 'tool', 1, 0, 0, 5, { id: 'j20261203-23210' + i + '-' + h, batch: 'fan 77aa11' }))); },   // batch:new
  () => { if (wanted.has('session')) SESSIONS[0].probably_alive = false; },   // session:down
  () => { if (wanted.has('session')) addedSessions.push({ id: 's2'.padEnd(40, 'b'), probably_alive: true, idle_seconds: 5, current: false }); },   // session:up
];
let stepAt = 0;
function want(name) {
  if (FIXTURE_NAMES.indexOf(name) < 0) return false;
  wanted.add(name); return true;
}
function step() {
  if (stepAt >= STEPS.length) return false;
  want('jobs');
  STEPS[stepAt++]();
  return true;
}
/* ?demo=1&sessions=N: N AgentCore sessions that are probably still up (the ops racks light one rack each) */
const SESS_PARAM = new URLSearchParams(location.search).get('sessions');
const DEMO_SESSIONS = SESS_PARAM !== null && /^\d{1,2}$/.test(SESS_PARAM) ? Array.from({ length: Number(SESS_PARAM) }, (_, i) => ({ id: ('d' + i).padEnd(40, 'c'), probably_alive: true, idle_seconds: 30 + i * 40, current: i === 0 })) : [];
function liveSessions() {
  const base = (wanted.has('session') ? SESSIONS.concat(addedSessions) : []).concat(DEMO_SESSIONS);
  return base.map(x => Object.assign({}, x));
}
const FAKE_MSGS = ['Reading the task and the repository layout.', '[tool] Read src/app/orders.py', 'The handler loads every row. I will add a limit.',
  '[tool] Edit src/app/orders.py', '[tool] Running: uv run pytest -q', '2 failed, 41 passed in 3.2s', 'The failing test expects the old page size.',
  '[tool] Edit tests/test_orders.py', '[tool] Sub-agent: explore the pagination helpers', '[tool] Running: uvx ruff check .', 'All checks passed!',
  '[tool] Read docs/changelog.md', 'Committing the change.', '[tool] Running: git commit -m "feat(api): Paginate orders"'];
function demoLines(j, n) {
  const out = ['kr: job ' + j.id + ' started'];
  for (let k = 1; k < n; k++) {
    let m = FAKE_MSGS[(k * 7 + j.short.charCodeAt(0)) % FAKE_MSGS.length];
    if (j.activity === 'subagent' && k === n - 1) m = '[tool] Sub-agent: write the tests for ' + j.short;
    else if (j.activity === 'blocked' && k === n - 2) m = 'kr-guard BLOCKED: git push to main is not allowed';
    else if (j.activity === 'tool' && k === n - 1 && !m.startsWith('[tool]')) m = '[tool] Read src/' + j.short + '.py';
    else if (j.activity === 'thinking' && k === n - 1 && m.startsWith('[tool]')) m = 'Thinking about the next step.';
    out.push(m);
  }
  if (j.state === 'finished') out.push('kr: exit code ' + j.exit_code);
  return out;
}
function demoCount(j) {
  if (j.state === 'finished' || j.activity === 'blocked') return j.lines;
  return j.lines + Math.floor((Date.now() / 1000 - demoStart) / 1.5);
}
/* ---- help desk (m-helpdesk.js): /api/health in demo mode. by default all is fine; #health=aws: the login expired;
   #health=session: a session is probably still up with no job running (billed). */
function demoHealth(path) {
  const mode = (path.split('mode=')[1] || '').split('&')[0] || 'ok';
  const ok = (id, label, detail, fix) => ({ id, label, status: 'ok', detail, fix: fix || null });
  const checks = [
    mode === 'aws' ? { id: 'aws', label: 'AWS login', status: 'bad', problem: 'AWS login expired', detail: 'The AWS login is expired or missing.', fix: 'aws sso login --profile demo' }
      : ok('aws', 'AWS login', 'S3 reads work.'),
    mode === 'session' ? { id: 'session', label: 'Session', status: 'warn', problem: 'session billed, no jobs running', detail: '1 session(s) probably still up with no job running, idle for 12 min. A running session is billed until it ends.', fix: 'ns stop' }
      : ok('session', 'Session', 'No session is running.'),
    ok('jobs', 'Job data', 'The newest job started 3 min ago.'),
    ok('version', 'Nightshift version', 'ns 0.1.0. Update when a new release is out.', 'ns upgrade'),
  ];
  return { overall: checks.some(c => c.status === 'bad') ? 'bad' : (checks.some(c => c.status === 'warn') ? 'warn' : 'ok'), checks, generated_at: Date.now() / 1000, ttl: 60 };
}
function demoApi(path) {
  return new Promise(resolve => {
    const now = Date.now() / 1000;
    if (path.split('?')[0] === '/api/health') return resolve(demoHealth(path));
    if (path === '/api/session') return resolve({ sessions: liveSessions(), idle_timeout: 3600, trusted_repos: ['acme/infra', 'acme/shop', 'acme/web'] });
    if (path.startsWith('/api/jobs?') || path === '/api/jobs') {
      const jobs = liveJobs().reverse().map(j => {
        const lines = demoLines(j, demoCount(j));
        const o = Object.assign({}, j); delete o.lines;
        o.last_line = lines[lines.length - 1].slice(0, 160);
        return o;
      });
      return resolve({ generated_at: now, developer: 'demo-dev', jobs });
    }
    const m = path.match(/^\/api\/jobs\/([^/]+)\/log\?offset=(-?\d+)/);
    const j = m && liveJobs().find(x => x.id === m[1]);
    if (!j) throw new Error('HTTP 404');
    let text = demoLines(j, demoCount(j)).join('\n') + '\n';
    let off = Number(m[2]);
    if (off < 0) off = Math.max(0, text.length - 16384);
    resolve({ text: text.slice(off), offset: text.length, done: j.state === 'finished' });
  });
}
window.krDemo = { jobs: DEMO_JOBS, api: demoApi, want, step };
})();
