'use strict';
// Demo data for kr office (open the page with ?demo=1). Loaded only in demo mode.
(function () {
/* ------------------------------------------------------------ demo data */
const demoStart = Date.now() / 1000;
const GH = ['https:', '', 'github.com'].join('/');   // keeps the page free of literal URLs
// J(n, short, role, mode, repo, summary, state, exit, activity, tools, subagents, blocked, lines, extra)
// extra: { inferred: true, branch: 'agent/x', compare: true, pr: 12, batch: 'fan 4a1b2c', result: {...}, live: true }
const DEMO_TOOLS = ['Read src/orders/api.py', 'Edit tests/test_checkout.py', 'Bash: uv run pytest -q', 'Grep: def paginate', 'Write docs/notes.md'];
const J = (n, h, role, mode, repo, summary, state, exit, activity, tools, subs, blocked, lines, extra) => {
  const x = extra || {}, slug = repo || 'acme/shop';
  const links = { compare: null, pr: null };
  if (x.branch && x.compare) links.compare = GH + '/' + slug + '/compare/' + x.branch;
  if (x.branch && x.pr) links.pr = GH + '/' + slug + '/pull/' + x.pr;
  return { id: x.id || 'j20261203-2' + String(10 + n).padStart(2, '0') + '00-' + h, short: h, role, role_source: x.inferred ? 'inferred' : 'set',
    mode, repo, summary, state, exit_code: exit, started_at: '2026-12-03T22:' + String(10 + n) + ':00Z', activity, last_tool: x.tool !== undefined ? x.tool : (tools ? DEMO_TOOLS[n % DEMO_TOOLS.length] : null), tools, subagents: subs,
    blocked, lines, branch: x.branch || null, branch_source: x.branch ? 'log' : null, links, result: x.result || null,
    elapsed: state === 'finished' ? 240 + n * 37 : 90 + n * 61, elapsed_approx: false, beat_age: state === 'finished' ? null : 8 + n % 40,
    live_log: !!x.live, batch: x.batch || null, blocked_last: x.block || null, subagent_names: x.names || [], error_line: x.err || null,
    tests: x.tests || null, model: x.model || null, base: null, resume_of: x.resume || null };
};
const DEMO_JOBS = (function () {
  return [
    J(1, '7fcd', 'dev', 'run', 'acme/shop', 'Fix the flaky checkout test and open a branch', 'running', null, 'tool', 14, 1, 0, 30, { branch: 'agent/fix-checkout-test', batch: 'fan 4a1b2c' }),
    J(2, 'a3e1', 'dev', 'run', 'acme/shop', 'Add pagination to the orders API', 'running', null, 'subagent', 22, 3, 0, 40, { branch: 'agent/orders-pagination', compare: 1, batch: 'fan 4a1b2c', names: ['explore the pagination helpers', 'write the tests'], model: 'claude-sonnet-4-5' }),
    J(3, '09bc', 'dev', 'run', 'acme/web', 'Migrate the settings page to the new form components', 'running', null, 'subagent', 31, 5, 0, 55, { inferred: true, live: true, batch: 'fan 4a1b2c' }),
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
  by('ff66').tests = { passed: 118, failed: 0 };
  by('d4f2').tests = { passed: 12, failed: 3 };
  by('55b7').elapsed = 25400;
})();
// m-archive.js: some finished jobs are dated on earlier days (the job count stays 21) so the archive shows boxes of several days
const ARCHIVE_DAYS = { '77d5': '2026-11-27T09:10:00Z', '88e8': '2026-11-27T15:40:00Z', '99a0': '2026-11-30T09:15:00Z', 'aab1': '2026-11-30T14:30:00Z',
  'bb22': '2026-12-01T10:05:00Z', 'cc33': '2026-12-01T16:40:00Z', 'dd44': '2026-12-02T10:20:00Z', 'ee55': '2026-12-02T15:50:00Z' };   // in the order of the jobs
DEMO_JOBS.forEach(j => { if (ARCHIVE_DAYS[j.short]) j.started_at = ARCHIVE_DAYS[j.short]; });
/* ------------------------------------------------------------ extra fixtures, on request (api.demo.want(name) from a module, or krDemo.want(name))
   The plain ?demo=1 page keeps its 21 jobs. A module that needs more asks for a fixture:
     'jobs'     a finished and a failed job, a blocked one, a stale one, a batch that is nearly done and a resumed job
     'session'  one session that is probably still up
   krDemo.step() then applies the next change of a script (a job finishes, one fails, one is blocked, one goes stale,
   a job is resumed, a batch starts, a session ends and another starts), so every event of the page can be seen
   without AWS: the page sees each change at its next poll (krOffice api.refresh() reads at once). krDemo.play(ms) runs
   the steps on a timer and krDemo.stop() ends it. */
const FIXTURE_NAMES = ['jobs', 'session', 'celebrate', 'elevator', 'triage'];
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
/* fixture 'celebrate' (m-celebrate.js): a kr flow that is about to be integrated, a fan batch that is about to finish and a fan job that fails.
   krDemo.celebrate('flow' | 'fan' | 'fail') applies the change. */
const CELEBRATE_JOBS = [
  Object.assign(J(0, 'f1a1', 'dev', 'run', 'acme/shop', 'Integrate the ship-it tasks', 'running', null, 'tool', 4, 0, 0, 10, { id: 'j20261203-232500-f1a1', batch: 'flow ship-it' }), { flow: 'ship-it', step: 'integrate', task: null, round: 1 }),
  J(0, 'f2b2', 'dev', 'run', 'acme/web', 'Rename the theme tokens, part 1', 'running', null, 'tool', 3, 0, 0, 8, { id: 'j20261203-232600-f2b2', batch: 'fan c0ffee' }),
  J(0, 'f3c3', 'dev', 'run', 'acme/web', 'Rename the theme tokens, part 2', 'running', null, 'tool', 3, 0, 0, 8, { id: 'j20261203-232700-f3c3', batch: 'fan c0ffee' }),
  J(0, 'f4d4', 'qa', 'run', 'acme/web', 'Check the icons, part 1', 'running', null, 'tool', 2, 0, 0, 7, { id: 'j20261203-232800-f4d4', batch: 'fan bad123' }),
];
CELEBRATE_JOBS.forEach((j, i) => { j.started_at = '2026-12-03T23:' + String(25 + i) + ':00Z'; });
// demo data for the compare module: the two finished jobs of the batch 'fan 9d8e7f' differ in diff size, tests and run time
(function () {
  const f = (h, d, tests, elapsed) => { const j = EXTRA_JOBS.find(x => x.short === h); if (j) { j.result = { status: 'clean', branch: null, head_branch: j.branch, reason: null, diff: d }; j.tests = tests; j.elapsed = elapsed; } };
  f('e1a1', { files: 4, added: 96, deleted: 12, commits: 2, subject: 'feat(invoice): Add totals' }, { passed: 52, failed: 0 }, 412);
  f('e2b2', { files: 2, added: 140, deleted: 0, commits: 1, subject: 'test(invoice): Cover totals' }, { passed: 61, failed: 0 }, 287);
})();
const addedJobs = [];   // jobs a script step adds
const SESSIONS = [{ id: 's1'.padEnd(40, 'a'), probably_alive: true, idle_seconds: 120, current: true }];
const addedSessions = [];
// 'elevator': two more sessions (one probably up, one ended) and the session of a few jobs (job_sessions of /api/session).
// The session of the other jobs is s1, listed only with 'session', so asking for 'elevator' alone never sends s1's session:up.
const ELEVATOR_SESSIONS = [{ id: 'e2'.padEnd(40, 'c'), probably_alive: true, idle_seconds: 900, age_seconds: 7200, mode: 'fan', current: false },
  { id: 'e3'.padEnd(40, 'd'), probably_alive: false, idle_seconds: 9000, age_seconds: 20000, mode: 'run', current: false }];
const ELEVATOR_JOBS = { e3c3: 'e2', e1a1: 'e2', a3e1: 'e2', e2b2: 'e3', '09bc': 'e3' };
function jobSessions() {
  const out = {}; if (!wanted.has('elevator')) return out;
  liveJobs().forEach(j => {
    const k = ELEVATOR_JOBS[j.short];
    if (k) out[j.id] = k.padEnd(40, k === 'e2' ? 'c' : 'd'); else if (wanted.has('session')) out[j.id] = SESSIONS[0].id;
  });
  return out;
}
/* fixture 'triage' (m-triage.js, #triage=demo): failed jobs with the exit codes the plain demo lacks: guard 6, timeout 124, setup 4 */
const TRIAGE_JOBS = [
  J(0, 't1a1', 'dev', 'run', 'acme/infra', 'Rotate the production keys and push the change', 'finished', 6, 'failed', 2, 0, 1, 6, { id: 'j20261203-232000-t1a1', err: '[guard] ERROR: the guard agent did not start' }),
  J(0, 't2b2', 'dev', 'run', 'acme/shop', 'Rewrite the search index builder', 'finished', 124, 'failed', 40, 0, 0, 60, { id: 'j20261203-232100-t2b2', branch: 'agent/search-index', err: 'error: the time limit was reached' }),
  J(0, 't3c3', 'ops', 'run', 'acme/web', 'Clean up the old build artifacts', 'finished', 4, 'failed', 0, 0, 0, 4, { id: 'j20261203-232200-t3c3', inferred: true, err: 'error: the workspace is gone' }),
  J(0, 't4d4', 'qa', 'run', 'acme/shop', 'Run the smoke tests against staging', 'finished', 124, 'failed', 22, 0, 0, 30, { id: 'j20261203-232300-t4d4', inferred: true }),
];
TRIAGE_JOBS.forEach((j, i) => { j.started_at = '2026-12-03T23:' + String(20 + i) + ':00Z'; });
function liveJobs() { return DEMO_JOBS.concat(wanted.has('jobs') ? EXTRA_JOBS : [], wanted.has('celebrate') ? CELEBRATE_JOBS : [], wanted.has('triage') ? TRIAGE_JOBS : [], addedJobs); }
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
function celebrate(kind) {
  want('celebrate');
  const done = { state: 'finished', exit_code: 0, activity: 'done', beat_age: null };
  if (kind === 'flow') setJob('f1a1', done);
  else if (kind === 'fan') { setJob('f2b2', done); setJob('f3c3', done); }
  else if (kind === 'fail') setJob('f4d4', { state: 'finished', exit_code: 1, activity: 'failed', beat_age: null, error_line: 'error: the icon check failed' });
  else return false;
  return true;
}
let stepAt = 0, timer = 0;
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
function play(ms) {
  clearInterval(timer);
  timer = setInterval(() => { if (!step()) clearInterval(timer); }, Math.max(500, Number(ms) || 6000));
  return true;
}
function stop() { clearInterval(timer); }
function liveSessions() {
  const base = wanted.has('session') ? SESSIONS.concat(addedSessions) : [];
  return base.concat(wanted.has('elevator') ? ELEVATOR_SESSIONS : []).map(x => Object.assign({}, x));
}
const FAKE_MSGS = ['Reading the task and the repository layout.', '[tool] Read src/app/orders.py', 'The handler loads every row. I will add a limit.',
  '[tool] Edit src/app/orders.py', '[tool] Running: uv run pytest -q', '2 failed, 41 passed in 3.2s', 'The failing test expects the old page size.',
  '[tool] Edit tests/test_orders.py', '[tool] Sub-agent: explore the pagination helpers', '[tool] Running: uvx ruff check .', 'All checks passed!',
  '[tool] Read docs/changelog.md', 'Committing the change.', '[tool] Running: git commit -m "feat(api): Paginate orders"'];
const WALK_TOOLS = { '4410': 'Running: uv run pytest -q', '7fcd': 'Running: git push origin agent/fix-checkout-test',   // m-walk.js (last_tool without the [tool] prefix, like the server)
  '09bc': 'Running: npm test', '55b7': 'Web search: queue library benchmarks' };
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
/* ---- help desk (m-helpdesk.js): /api/health in demo mode. #health=ok: all fine; #health=aws: the login expired;
   otherwise (and by default) a session is probably still running. */
function demoHealth(path) {
  const mode = (path.split('mode=')[1] || '').split('&')[0] || 'session';
  const ok = (id, label, detail, fix) => ({ id, label, status: 'ok', detail, fix: fix || null });
  const checks = [
    mode === 'aws' ? { id: 'aws', label: 'AWS login', status: 'bad', detail: 'The AWS login is expired or missing.', fix: 'aws sso login --profile demo' }
      : ok('aws', 'AWS login', 'S3 reads work.'),
    mode === 'session' ? { id: 'session', label: 'Session', status: 'warn', detail: '1 session(s) probably still running. A running session costs money.', fix: 'kr stop' }
      : ok('session', 'Session', 'No session is running.'),
    ok('jobs', 'Job data', 'The newest job started 3 min ago.'),
    ok('version', 'kr version', 'kr 0.1.0. Update when a new release is out.', 'kr upgrade'),
  ];
  return { overall: checks.some(c => c.status === 'bad') ? 'bad' : (checks.some(c => c.status === 'warn') ? 'warn' : 'ok'), checks, generated_at: Date.now() / 1000, ttl: 60 };
}
// terminal module: the same log with ANSI colours (tool lines cyan, guard blocks red, test results green or yellow)
function demoAnsi(text) {
  return text.split('\n').map(l => l.startsWith('[tool]') ? '\u001b[36m' + l + '\u001b[0m'
    : l.startsWith('kr-guard BLOCKED') ? '\u001b[1;31m' + l + '\u001b[0m'
    : /failed/.test(l) ? '\u001b[33m' + l + '\u001b[0m'
    : /passed!?$|passed in/.test(l) ? '\u001b[32m' + l + '\u001b[0m'
    : l.startsWith('kr:') ? '\u001b[2m' + l + '\u001b[0m' : l).join('\n');
}
function demoApi(path) {
  return new Promise(resolve => {
    const now = Date.now() / 1000;
    if (path.split('?')[0] === '/api/health') return resolve(demoHealth(path));
    if (path === '/api/session') return resolve({ sessions: liveSessions(), idle_timeout: 3600, job_sessions: jobSessions() });
    if (path.startsWith('/api/jobs?') || path === '/api/jobs') {
      const jobs = liveJobs().reverse().map(j => {
        const lines = demoLines(j, demoCount(j));
        const o = Object.assign({}, j); delete o.lines;
        o.last_line = lines[lines.length - 1].slice(0, 160);
        o.last_tool = WALK_TOOLS[j.short] || o.last_tool || null;   // m-walk.js: what the agent does, so a few of them walk to a room
        return o;
      });
      return resolve({ generated_at: now, developer: 'demo-dev', jobs });
    }
    const m = path.match(/^\/api\/jobs\/([^/]+)\/log\?offset=(-?\d+)/);
    const j = m && liveJobs().find(x => x.id === m[1]);
    if (!j) throw new Error('HTTP 404');
    let text = demoLines(j, demoCount(j)).join('\n') + '\n';
    if (path.includes('&ansi=1')) text = demoAnsi(text);   // m-terminal.js asks for colours; the plain log viewer never does
    let off = Number(m[2]);
    if (off < 0) off = Math.max(0, text.length - 16384);
    resolve({ text: text.slice(off), offset: text.length, done: j.state === 'finished' });
  });
}
window.krDemo = { jobs: DEMO_JOBS, api: demoApi, fixtures: () => FIXTURE_NAMES.slice(), want, celebrate, step, play, stop };
// m-weather.js: the demo page shows a snowy winter day whatever the date (the prefs weather-sky and weather-season still override it)
window.krDemo.weather = { season: 'winter', sky: 'snow' };
// cost alarm (m-accountant.js): with no budget set, the demo budget is chosen so that the estimate sits at this share of it
const DEMO_BUDGET_SHARE = 0.85;
window.krDemo.budgetShare = DEMO_BUDGET_SHARE;
})();
