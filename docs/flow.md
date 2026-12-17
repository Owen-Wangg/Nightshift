# ns flow

`ns flow` runs the [multi-agent workflow](user-guide.md#multi-agent-workflows) from one manifest file: plan, work, test, review, fix and integrate. The orchestrator runs on your machine. It starts jobs on AgentCore with the same code as `ns fan` (agent jobs) and `ns exec` (test jobs), and reads each job's `exit_code` and `output.log` from the S3 copy of the job folders. It never runs `git push` or `git merge` itself: workers push their `agent/*` branches, and one integration job on AgentCore merges them (a script, see step 6).

```bash
ns flow flow.yaml --dry-run                 # check the manifest, print the plan and the job count; starts nothing
ns flow flow.yaml --repo OWNER/NAME         # run it (at most 8 jobs: 2 tasks fit, 3 need --max-jobs 9 or more)
ns flow flow.yaml --repo OWNER/NAME --max-jobs 20
ns flow flow.yaml --repo OWNER/NAME --engine claude --model sonnet --protect-tests  # flags for every agent job
ns flow flow.yaml --repo OWNER/NAME --resolve  # integrate with an agent job that may resolve conflicts (default: the ns merge script)
```

Run it from a clone of the repository the flow works on. The test jobs upload a snapshot of that clone like `ns exec` does, then check out the pushed branch, so ns refuses a `--repo` that is neither the clone's own repository nor one of its GitHub remotes. A clone of the upstream with a fork remote can run a flow on the fork, where the agents push.

## Manifest

YAML (a small subset: maps, lists, plain or quoted values, `[a, b]` lists and `|` text blocks) or JSON. Quote `name`, `id` and `branch` values that are only digits (`id: "007"`); unquoted they are numbers and are refused. Nested lists (`- - a`) are not supported. In a plain (unquoted) `prompt`, `goal` or `command` value, the text after ` #` is a YAML comment and is dropped; ns prints a warning with the line number. Quote the value or use a `|` block when the `#` belongs to it. Test commands run with `set -o pipefail`, so `pytest | tail` fails when pytest fails. Start a glob that begins with `*` with a quote. Duplicate keys are refused in YAML and in JSON.

```yaml
name: login-fix                 # integration branch: agent/integration-login-fix
goal: Fix the login timeout and show a clear error
base: main                      # optional; default: the repository's default branch
max_fix_rounds: 2               # optional; default 2, hard maximum 5
engine: kiro                    # optional; kiro or claude, for every agent job
planner:                        # optional; one read-only job that writes shared decisions
  prompt: Decide the error type and message names both tasks must use.
  engine: claude                # optional; overrides the top-level engine
tasks:
  - id: api
    branch: agent/login-api
    files: [src/api/, docs/api.md]
    prompt: Return a 504 with code LOGIN_TIMEOUT when the identity call times out.
  - id: ui
    branch: agent/login-ui
    files:
      - src/ui/login/**
    prompt: Show the LOGIN_TIMEOUT message on the login page.
    engine: claude              # optional; overrides the top-level engine
test:
  command: npm ci && npm test
reviewer:
  prompt: Check error handling and that no secrets are logged.
```

ns checks the manifest before anything starts and lists every problem at once:

- Unknown keys are refused at every level. Required: `name`, `goal`, `tasks`, `test.command`, `reviewer.prompt`, and `id`, `branch`, `files`, `prompt` in each task.
- `name` and task `id` are lowercase letters, digits and `-`. Each `branch` is `agent/<lowercase name>` and unique.
- `files` are paths relative to the repository root (folders and `*` globs allowed). ns normalises them (`./src//a.py` becomes `src/a.py`); absolute paths, `..`, `.github` and `.github/workflows` are refused. No two tasks may own overlapping entries. The overlap check is conservative: two globs in the same folder count as overlapping, and `.` (the whole repository) overlaps everything.
- A task branch may not equal, or differ only by case from, `agent/integration-<name>` or the `base`, and may not be a folder of one of them (`agent/a` and `agent/a/b`). Ref names git refuses (a part ending in `.lock` or starting with `.`) are rejected.
- At most 8 tasks, 50 files per task, 8000 characters per text. The default job limit of 8 does not fit 8 tasks (see "Jobs" below: 8 tasks need at least 19 jobs, `--max-jobs 19`).

Agent jobs (planner, workers, reviewer, fix rounds) run on the same engine as `ns run` unless the manifest says otherwise. Without any `engine` key that is `NS_ENGINE`, else the engine saved by `ns engine`, else claude. A top-level `engine: kiro` or `engine: claude` sets the engine of every agent job; `ns flow --engine` replaces that top-level value (an `engine` on a task, `planner` or `reviewer` still wins). `--model` and `--protect-tests` apply to every agent job, as in `ns run` (`--model` for claude takes sonnet, haiku or opus). An `engine` on a task, on `planner` or on `reviewer` overrides it for that job. A fix round uses the engine of its task. With `--resolve`, the integration job uses the top-level engine (the default integration is a script and uses no engine). Any other value is listed with the other manifest problems. `--dry-run` prints the engine of each job; one marked `(default)` comes from `NS_ENGINE` or the saved engine. The engine is also recorded in each job's spec and job record.

The file lists go into each worker's prompt. ns also checks them after the worker: each test job first lists the files its branch changed against the base (`git diff --name-only <base>...<branch>`, the base being `base` or the remote's default branch). A changed file outside the task's `files` is a violation. It counts as a failed task: there is a fix round with the file names in the prompt, and nothing is integrated while one remains. Paths are compared unquoted (`core.quotepath=off`, and git's C-style quoting is undone). If the list can't be produced (for example the base can't be fetched) and the tests otherwise pass, the flow stops as unresolved with that task listed, because it never integrates with the ownership rule unchecked. The check runs inside the test job, so it adds no job.

## Steps

The steps below are the order of the state machine. ns does not wait for a whole step before it starts the next job of a task (see [Pipelining](#pipelining)).

Every marker word in the prompts carries a random per-run suffix of 16 hex characters, for example `NS_REVIEW_DONE_3fa9c01d27b4e856`. ns reads only markers with this run's suffix, so a line in the repository, a test log or a tool output that looks like a marker (or a marker left by an earlier flow) is not taken for one. The step descriptions below use the short names. There is no flag for this.

1. **Plan** (only with `planner`). One `ceo` job prints the plan between lines `NS_PLAN_BEGIN_<nonce>` and `NS_PLAN_END_<nonce>`. The plan (at most 3000 characters) goes into every worker prompt. No plan block stops the flow.
2. **Work.** One `dev` job per task, started together like `ns fan`. The test of a task starts when that task's worker exits 0, not when all workers are done. Each prompt has the goal, the plan, the task, the owned files, the branch to push and the test command.
3. **Test.** One `ns exec` job per worker that exited 0. A test job that fails to start (ns gets no job ID) is started again, up to 2 times per flow, without using a fix round (the new job still counts toward the job limit); after that it counts as a test failure. It runs `git fetch <your fork URL> <branch>`, checks out `FETCH_HEAD` and runs `test.command`. The exit code is the verdict.
4. **Review.** When every task's tests pass, one `board` job reviews all branches. ns reads only lines that start with `NS_FINDING <task-id>: ...` and needs the reviewer to exit 0 and print a final `NS_REVIEW_DONE_<nonce>` line. Without both the flow stops. A line that starts with `NS_FINDING` but does not parse (wrong-case id, missing colon, a literal `<task-id>`, or a missing or wrong suffix) is reported as unresolved, and the flow never integrates on it.
5. **Fix.** Tasks whose worker failed, whose tests failed, or that have findings get a new worker job. It starts from the task's branch (or from the base when the worker never exited 0, and then the prompt says the branch may not exist) and its prompt has the failures and findings, marked as data. A worker with no exit code that may still be running (a batch that timed out, see Waiting below) gets no fix round: the flow stops and lists it as unresolved. A worker that crashed (no exit code and a heartbeat stale for 15 minutes) or left an unreadable exit code is known to have ended, so it gets a fix round like any failed worker. Then steps 3 and 4 run again.
6. **Integrate.** One `ns exec` job runs the deterministic merge script of [`ns merge`](merge.md), with no AI. It creates `agent/integration-<name>` from the base, prechecks the task branches, merges the conflict-free ones first with `git merge --no-ff`, and pushes only that branch to your fork. It prints a line that contains only `NS_INTEGRATE_DONE_<nonce>` when every branch merged. If any branch conflicts (or would bring conflict markers) it pushes nothing, prints `NS_INTEGRATE_CONFLICT_<nonce>` followed by the branch names, and exits 7 or 8; the flow then stops as `integrate-failed` and the log has the full report of conflicting pairs and files (`NS_MERGE_RESULT`). The flow also stops as `integrate-failed` when the job exits non-zero or prints no `NS_INTEGRATE_DONE_<nonce>` line, or when the merge script skipped a task branch (the message lists the branches that were not integrated). It runs no tests, the final test does. With `ns flow --resolve` this step is the earlier agent job instead (a `ceo` job told to merge in manifest order, abort and print `NS_INTEGRATE_CONFLICT_<nonce> <branch>` on a conflict), because only an agent can settle a conflict; the same markers are used.
7. **Final test.** One `ns exec` job runs `test.command` on `agent/integration-<name>`.

ns does not open a PR. Compare the integration branch on GitHub yourself.

## Pipelining

The state machine in `advance` still works one batch at a time and decides every step, so the rules above do not change. `run_flow` reads every running job on each poll and, as soon as one result is known, starts the job that `advance` would start for that task once its batch is complete:

- A worker (work or fix) that exits 0: its test job starts at once, while the other workers still run.
- A worker that failed, or a test that failed: that task's fix job starts at once, as long as the next fix round is within `max_fix_rounds`. A fixed task is tested again as soon as its own fix exits 0.
- The review starts when the last test of the round has passed, as before. The fix jobs for review findings start when the review ends.

The early job is built by the same code as the batch job (same key, prompt and command). When `advance` reaches the batch, a job with the same key and an identical request is taken over, not started again. A request that differs is started again, and the early job stays in the table as unused.

The limits still hold, and they are checked in Python before an early start:

- **Jobs.** An early job starts only when the jobs started so far, the early jobs nobody has taken over, this job, the tests still to come in the batch and the last three steps (review, integrate, final test; for a fix also its test) fit in the limit. Otherwise nothing starts early and `advance` applies the limit to the batch as before. In the fakes the outcome, job count and fix rounds match the batch-at-a-time flow for every limit tried.
- **Fix rounds.** `fix_rounds` is still counted only by `advance`. An early fix has the key of the round it would get in the batch (`fix:<task>:<n+1>`), and it starts only when `n + 1` is within the limit. A task's retest therefore never counts as a new round.
- **Stops.** A worker that may still be running (no exit code) starts nothing early and stops the flow as before. If the flow stops while jobs started early are not taken over (for example another worker timed out), they are added to the table with the note `started early, not used`, counted in "Jobs started", and left to finish; their ID is reported as possibly still running if they have no exit code, and the session is then left running.
- **Waiting.** The 5 hour timeout counts from the moment a batch is reached, for each job of it.

## Limits counted by ns

These are checked in Python by the orchestrator, not left to an agent prompt:

- **Fix rounds.** `max_fix_rounds` (default 2, hard maximum 5, 0 allowed) caps how many fix rounds start. When failures or findings remain after the last round, the flow stops and prints them under "Unresolved". A finding for a task id that is not in the manifest cannot be given to a worker, so it also stops the flow.
- **Jobs.** At most 8 jobs per flow unless you pass `--max-jobs N`. The minimum (every step once, no fix round) is `2 x tasks + 3` (a worker and a test per task, then review, integrate and final test), plus 1 with a `planner`. Each fix round adds one fix job and one test per task it fixes, plus a review, so the worst case is the minimum plus `rounds x (2 x tasks + 1)` (3 tasks, 2 rounds: 9 + 14 = 23); `--dry-run` prints both numbers. With the default limit of 8, 2 tasks without a planner need 7 and leave one spare job, so a fix round does not fit: raise `--max-jobs`. A flow whose minimum is over the limit is refused before anything starts, also with `--dry-run`. ns starts a fix round only when its fix jobs, their tests, and review, integrate and final test all still fit; otherwise it stops with the task under "Unresolved" and says to raise `--max-jobs`, instead of spending jobs on a round that could not end in an integrated branch.
- **Waiting.** ns polls S3 after 1, 1 and 2 seconds and then every 2 seconds while up to 4 jobs run (every 4 seconds while more run). It reads a finished job's log from `output-final.log` (which the runtime puts to S3 when the job ends) and falls back to `output.log` when the final copy is missing or cut short. A failed S3 read is retried on the next poll; a poll in which any read fails counts as one error (however many jobs were read), a clean poll resets the count, and 5 failed polls in a row abort the flow. Jobs started early are read in the same poll. A batch whose jobs have no exit code after 5 hours counts those jobs as failed, but such a job may still be running and pushing. For a worker, ns starts no fix round on its branch and stops with the task under "Unresolved"; check it with `ns status`, wait for it or run `ns stop`, then run the flow again with new branch names (see "Session and output"). A job with no exit code whose heartbeat has been missing for 15 minutes is reported at once as probably crashed, without waiting for the 5 hours, unless the session says the job is still running (ns asks it with `ns-remote status`; the S3 copy of the heartbeat can lag by many minutes) or the session can't be reached and only the S3 rule is left; for a worker this is a failure that takes a fix round. An exit code file that can't be read as a number is treated the same way. Only a job that timed out with no exit code at all stops the flow as "may still be running". A job with no heartbeat at all is still waited for. Such jobs leave the session running, so you can inspect them.
- **Long logs.** ns keeps the first 50,000 and last 150,000 characters of a job log, plus every `NS_` marker line and `NS_PLAN` block from the middle (up to 50,000 characters), so markers printed early in a long run are still read.

## Session and output

Before it starts, ns refuses to run when `agent/<task>` branches or the integration branch already exist on your fork (they may hold work from an earlier run). Delete them or change the names. If ns can't check, it says so and goes on.

If no session was running, `ns flow` opens one, and stops it at the end (also after an error or Ctrl+C), unless a job has no exit code and may still be running; then it is left running. After Ctrl+C or a failure, the message lists the jobs of the batch that was running as well as those of finished batches. A session that was already running is left running, with a reminder to run `ns stop`. Job logs and pushed branches stay.

There is no resume. After an interrupted, timed-out or stopped flow, ns prints what to do: delete the `agent/<task>` and `agent/integration-<name>` branches the flow pushed, or change the branch names and the flow name in the manifest, then run it again. Jobs that have no exit code (listed after the interruption and in the table) may still be running and pushing to those branches, so wait for them in `ns status`, or run `ns stop`, before you delete branches or start again.

At the end ns prints a table with one row per job (step, task, last 4 characters of the job ID, exit code, note), the result, the number of jobs started and fix rounds used, and the unresolved items. The exit code is 0 only when the final test on the integration branch passed. Each job is also listed in `ns status`, `ns logs` and `ns office`.

## What ns flow does not do

- The `NS_*` markers and "do not push" for the planner and reviewer are instructions to the agents. The ns-guard hook still blocks pushes to `main`, `master` and `develop`, force pushes and `.github/workflows` edits, as for any `ns run`.
- The integration branch is named `agent/integration-<name>` so the agent steering and guard allow the push. It is confirmed by the final test job, which fails when the branch can't be fetched.
- Test jobs use the shared `ns exec` workspace (or a fresh one when it is busy), so they also upload a snapshot of your local clone first.
- The S3 copy of a job folder can lag. ns waits up to 4 extra polls for the runner's last log line before it reads the markers.
