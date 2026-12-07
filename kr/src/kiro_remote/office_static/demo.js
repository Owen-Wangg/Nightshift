'use strict';
// Demo data for kr office (open the page with ?demo=1). Loaded only in demo mode.
(function () {
/* ------------------------------------------------------------ demo data */
const demoStart = Date.now() / 1000;
const GH = ['https:', '', 'github.com'].join('/');   // keeps the page free of literal URLs
const DEMO_JOBS = (function () {
  // J(n, short, role, mode, repo, summary, state, exit, activity, tools, subagents, blocked, lines, extra)
  // extra: { inferred: true, branch: 'agent/x', compare: true, pr: 12, batch: 'fan 4a1b2c', result: {...}, live: true }
  const J = (n, h, role, mode, repo, summary, state, exit, activity, tools, subs, blocked, lines, extra) => {
    const x = extra || {}, slug = repo || 'acme/shop';
    const links = { compare: null, pr: null };
    if (x.branch && x.compare) links.compare = GH + '/' + slug + '/compare/' + x.branch;
    if (x.branch && x.pr) links.pr = GH + '/' + slug + '/pull/' + x.pr;
    return { id: 'j20261203-2' + String(10 + n).padStart(2, '0') + '00-' + h, short: h, role, role_source: x.inferred ? 'inferred' : 'set',
      mode, repo, summary, state, exit_code: exit, started_at: '2026-12-03T22:' + String(10 + n) + ':00Z', activity, tools, subagents: subs,
      blocked, lines, branch: x.branch || null, branch_source: x.branch ? 'log' : null, links, result: x.result || null,
      elapsed: state === 'finished' ? 240 + n * 37 : 90 + n * 61, elapsed_approx: false, beat_age: state === 'finished' ? null : 8 + n % 40,
      live_log: !!x.live, batch: x.batch || null, blocked_last: x.block || null, subagent_names: x.names || [], error_line: x.err || null,
      tests: x.tests || null, model: x.model || null, base: null, resume_of: x.resume || null };
  };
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
function demoApi(path) {
  return new Promise(resolve => {
    const now = Date.now() / 1000;
    if (path === '/api/session') return resolve({ sessions: [], idle_timeout: 3600 });
    if (path.startsWith('/api/jobs?') || path === '/api/jobs') {
      const jobs = DEMO_JOBS.slice().reverse().map(j => {
        const lines = demoLines(j, demoCount(j));
        const o = Object.assign({}, j); delete o.lines;
        o.last_line = lines[lines.length - 1].slice(0, 160);
        return o;
      });
      return resolve({ generated_at: now, developer: 'demo-dev', jobs });
    }
    const m = path.match(/^\/api\/jobs\/([^/]+)\/log\?offset=(-?\d+)/);
    const j = m && DEMO_JOBS.find(x => x.id === m[1]);
    if (!j) throw new Error('HTTP 404');
    const text = demoLines(j, demoCount(j)).join('\n') + '\n';
    let off = Number(m[2]);
    if (off < 0) off = Math.max(0, text.length - 16384);
    resolve({ text: text.slice(off), offset: text.length, done: j.state === 'finished' });
  });
}
window.krDemo = { jobs: DEMO_JOBS, api: demoApi };
})();
