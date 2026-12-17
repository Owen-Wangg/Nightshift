# User Guide

Nightshift runs coding agents (Claude Code by default) on their own cloud machine in your AWS account, so your laptop stays free and the work continues while you sleep. You give the agent a task with `ns run`, close the laptop, and later find an `agent/*` branch on your fork with a link for opening the pull request. `ns office` shows your jobs as characters in a local pixel-art office. This guide covers how to use `ns` from a developer's laptop. Setup is in the [Deployment Guide](deployment-guide.md).

The command is `ns` (the longer alias `night` works too). The old name `kr` is still a working alias, so existing scripts keep running; every example here works with any of the three names. Claude Code on Amazon Bedrock is the main engine. Kiro is an optional second engine, and the parts that only the Kiro engine uses are marked **Kiro engine only** (`ns attach`, the repository's `.kiro/` configuration).

## First 15 minutes

1. Install `ns` (step 1 below).
2. Check the prerequisites and create your GitHub token (step 2), then run `ns onboard` (step 3, roughly 5 minutes).
3. In any git repository, run `ns exec "echo hi"`. It runs on your current files, uses no AI and prints `hi`.
4. Run `ns run "Explain what this repository does"`. It runs on Claude Code on Amazon Bedrock unless you chose Kiro. When it ends, `ns logs` shows the output. A task that changes code ends with an `agent/*` branch on your fork and a compare link.
5. Run `ns stop` so the session stops billing. If a command misbehaves, run `ns doctor`.

Everything else is reference. The command table is in step 4 of the quick start, and the limits are at the end of this page.

## ns quick start

Your team lead has set up the account once (or you did, if you work alone: see [Getting started](getting-started.md); see [Setting up an account](deployment-guide.md#ns-setting-up-an-account-leads)). Then, on your laptop:

**1. Install** (needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and git; git must be able to read the repository, which matters if you install from a private fork):

```bash
uv tool install "git+https://github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr"
```

A fork installs the same way: replace `Owen-Wangg` with the fork owner. Working alone with no lead? Start with [Getting started](getting-started.md).

**2. Check the prerequisites for your engine, and get a GitHub token.** You need the prerequisites of at least one engine:

- **Claude Code on Amazon Bedrock (the default).** An AWS account where access to the Anthropic models (Sonnet, Haiku, Opus) is enabled in Amazon Bedrock. An admin enables it once in the account. By default ns calls Bedrock in `ca-central-1` through `us.` cross-Region inference profiles (the stack parameters `BedrockRegion` and `BedrockProfilePrefix` change this, see the [Deployment Guide](deployment-guide.md#ns-setting-up-an-account-leads)), and `global.` profiles are denied. The runtime role signs the calls, so Claude needs no API key. See the [data residency table](security-guide.md#claude-engine-data-residency-iam-and-guard).
- **Kiro (optional).** A Kiro Pro+ subscription and a **Kiro API key** from [app.kiro.dev](https://app.kiro.dev). Your Kiro admin has to enable API keys.

You always need a **GitHub fine-grained token** on your own account. Limit it to the repositories the agent should push to (normally your forks), with Contents and Pull requests set to read and write, and everything else to no access.

**3. Set up your runtime** (roughly 5 minutes; every duration in this guide is approximate):

```bash
aws sso login --profile <PROFILE>
ns onboard --profile <PROFILE> --region <REGION>
```

`ns onboard` and `ns upgrade` stop before changing anything if the stack has `MaxLifetimeSeconds` below `JobTimeoutSeconds` + 1800 (edit the parameters in CloudFormation, see the [Deployment Guide](deployment-guide.md#change-the-maximum-lifetime-of-an-existing-runtime)). `ns onboard` also refuses a new name whose runtime name (prefix and name joined with `_`) another stack already uses; pick another `--name`. It checks the Region first: only `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1` and `ca-central-1` work, and it stops before any prompt for another one. If the shared base stack is missing it says so: a lead runs `ns admin deploy-base` and then `ns admin build-image`. It asks which engines you want (`claude`, `kiro` or both; the default is `claude` only), then asks with hidden input for your GitHub token and, only if you chose Kiro, your Kiro API key. It stores them in AgentCore Token Vault. `KR_ENGINES=claude,kiro` answers the engine question in automation, and `KR_KIRO_API_KEY` supplies the Kiro key. Re-running onboard keeps the engines you chose and the stored Kiro key (press Enter at the prompt). It then asks for a monthly budget in US dollars (suggested 100, `0` for none) and an email for the alerts, unless a budget is already set or there is no terminal (see [Cost guardrails](#cost-guardrails)). If your AWS login name changes between logins (`botocore-session-*`, an `i-*` instance id or the root user) it asks for `--name`. It then deploys your own runtime and runs `ns doctor` to check everything. Your settings go in `~/.nightshift/config.json`. Older installs keep them in `~/.kiro-remote`, which is still read when it is the only settings folder; `ns migrate` copies it (see the command table). `KR_CONFIG_DIR` overrides both.

**4. Use it** from inside any git repository:

| Command | What it does |
|---------|--------------|
| `ns exec "npm test"` | Runs a command on your **current local changes**, uncommitted ones included, and streams the output. No AI, so no engine is involved. Its exit code is the command's. |
| `ns exec "npm run build" --fetch dist` | Same, then downloads `dist/` into the current folder |
| `ns shard --jobs 4 -- pytest -q tests` | Splits a pytest run by test file across 4 microVMs (one new session each, started together), waits for all, prints one table and the failed test ids, and exits 0 only if every shard passed. Each shard runs your command with only its own files, so `-n auto` still works inside each microVM. ns stops the sessions it started when it is done, on Ctrl+C and on errors. See [ns shard](shard.md). |
| `ns run "Fix the flaky login test"` | Gives the agent (your default engine: Claude unless you chose Kiro) a task in a fresh copy of the repository from GitHub: it sees only what is pushed, not your local or uncommitted changes (use `ns exec` for those). The agent pushes an `agent/*` branch to your fork and prints a link for opening the PR. |
| `ns fan prompts.txt` | Starts one background `ns run` per line of the file (`-` reads standard input), all with the same `--repo`, `--base` and `--model`, and prints the job IDs. Refuses an empty file, a blank line, or more than 8 prompts (`--max-jobs N` raises the limit; `0` or a negative number is a usage error from the argument parser, exit code 2). With `--new-session` the jobs are spread over the idle sessions of your warm pool (`ns pool`), round robin, at most 3 jobs per session; with no pool, or no idle pool session, one new session runs them all. |
| `ns fan prompts.txt --stop-when-done` | After starting the jobs, waits until every job it started has an `exit_code` in S3 (the read `ns status` uses; no microVM is started, checked every 1 second at first, then up to every 3 seconds), then stops the fan session; exits 1 if any job's `exit_code` is not 0. `--timeout MINUTES` stops waiting after that long (default 450, which is the default job limit of 7 h 30 min; ns itself does not know the stack's `JobTimeoutSeconds`, so raise `--timeout` if you raised that). Ctrl+C, a timeout, five failed S3 reads in a row, or a failed stop leave the session running and print `ns stop --session ...`. It also leaves the session running if another job of this machine on the same session has no `exit_code` yet, and it never stops any other session. Jobs that can't be confirmed as started (`[unconfirmed]`) prevent the automatic stop. After the last `exit_code` it waits until 60 seconds have passed since that file was written (20 seconds when S3 gives no time) for the final log lines, then re-checks other jobs. A job with no `exit_code` and no heartbeat in S3 for 15 minutes, seen on two polls in a row, counts as dead only if the session agrees: ns then asks the session (`kr-remote status`, which may wake it) and a job it reports as running or finished is still waited for. If the session can't be reached, the S3 rule alone decides. A dead job makes ns stop waiting for it, leave the session running and exit 1; another job on the session with that state no longer blocks the stop. |
| `ns fan prompts.txt` with `[files: ...]` | A line may declare the files or folders its prompt may edit: `[files: src/api/, docs/api.md] Add the endpoint`. Entries are comma separated, relative to the repository, with no `..`; globs such as `src/*.py` work. Write it after the optional role (`qa: [files: tests/] Add tests`) and before the prompt; the tag is removed from the prompt. An empty list, an absolute or `..` path, or a tag with no prompt is refused with the line number. Before any job starts, ns compares the declared lists of all lines with the overlap rule `ns flow` uses (conservative: two globs in one folder overlap, and so does an entry like `.` or an unusable path) and refuses with one line per overlapping pair, such as `line 1 and line 3: 'src/' overlaps 'src/a.py'`. `--allow-overlap` starts the jobs anyway. A line with a list gets a sentence appended to its prompt: the agent owns only those paths and must not change any other file. ns does not check the changed files afterwards, so this is guidance for the agent, not enforcement. Lines without `[files: ...]` are neither compared nor changed. |
| `ns flow flow.yaml --repo OWNER/NAME` | Runs plan, work, test, review, fix and integrate from one manifest and prints a summary table. `--dry-run` checks the manifest and prints the plan and job count without starting anything. Fix rounds (default 2, at most 5) and jobs (8; `--max-jobs N` raises it) are counted by ns. A flow needs `2 x tasks + 3` jobs at least (one more with a planner), so the default of 8 fits only 2 tasks without a planner and leaves no room for a fix round. `--engine`, `--model` and `--protect-tests` apply to every agent job; without `--engine` the flow uses the same default engine as `ns run`. The integrate step is the deterministic script of `ns merge` (no AI); `--resolve` uses an agent job there instead, so it can resolve conflicts. See [ns flow](flow.md). |
| `ns merge 'agent/office-*' --test "npm test"` | Merges many `agent/*` branches (names or globs, matched against your fork) into one integration branch with one job and no AI: it prechecks every pair, merges conflict-free branches first (merge commits, no fast-forward), reports all conflicting pairs and files at once, runs `--test` and pushes only the integration branch (`--into agent/integration-NAME` or `integration/NAME`, `--base main`). Exit 7: conflicts, 8: conflict markers refused, 9: tests failed, nothing pushed. `--resolve` starts one `ns run` agent on the branch when conflicts remain. See [ns merge](merge.md). |
| `ns ship 'agent/office-*' --into integration/NAME --test "npm test"` | Needs `--test CMD`, or `--no-test` to ship untested (the two exclude each other; `--no-test` prints a warning and writes it into the PR body). Needs `gh` installed and logged in on your laptop; the PR goes to `main`. Runs `ns merge` and, only when it passed and the tests exited 0, opens the upstream PR with `gh`, merges it, fast-forwards local `main`, pushes `main` to your fork and deletes the merged branches on the fork. `--dry-run` prints the steps. See [ns ship](merge.md#ns-ship). |
| `ns eval list`, `ns eval setup`, `ns eval run --tasks t01,t02 --max-usd-total 4 --yes` | Runs the repository's eval tasks (`evals/`) through `ns run` and grades each result locally with hidden tests. `list` shows the tasks, `setup` publishes the task repositories to your GitHub account, `run` refuses to start when the worst-case cost exceeds `--max-usd-total` and asks for confirmation unless `--yes` is given. Real Bedrock spend; there is no published score yet, so run it yourself. See [docs/evals.md](evals.md). |
| `ns office` | Opens a read-only local pixel-art office where each job is a character; click one for its live log. Shows the newest 30 jobs; `--limit N` (1 to 100) changes that. See [ns office](#ns-office). |
| `ns run --protect-tests "..."` | Same as `ns run`, and also asks the guard to block edits to existing test files for this job. Also accepted by `ns resume` and `ns fan`. See [Protecting existing tests](#protecting-existing-tests). |
| `ns engine [kiro\|claude]` | Shows the default agent engine and where it comes from, or saves `kiro` or `claude` as the default in `config.json` in your settings folder (`~/.nightshift`; needs `ns onboard` first). See [Choosing an engine](#choosing-an-engine). |
| `ns run --engine kiro "..."` | Runs this job with Kiro (or `--engine claude` for Claude Code on Amazon Bedrock) instead of your default engine. Also accepted by `ns fan`. On `ns resume`, `--engine OTHER` is a handoff, see [Choosing an engine](#choosing-an-engine). |
| `ns run --max-usd 5 "..."` | Caps the model spend of one Claude job at 5 US dollars (also on `ns fan` and `ns resume`; Claude only, the number must be above 0). The runtime passes it to Claude Code as its budget (`KR_CLAUDE_MAX_USD`); without it the stack's `JobMaxUsd` (default 20) applies. The figure is estimated from tokens, so treat it as approximate. `ns fan` first prints the worst case, jobs x cap. |
| `ns run --role qa "..."` | Records the job's role (`ceo`, `board`, `dev`, `qa`, `research`, `ops`, or `judge` stored as `board`) for [ns office](#ns-office). Also accepted by `ns resume` and `ns fan`; in `ns fan` files a line can start with `<role>:`. |
| `ns resume "Also add a test"` | Follow-up in the same conversation (defaults to the last task; or `ns resume <job> "..."`). If the session that ran the job has ended, it starts a new one (ns does not wake a session it already knows has ended: stopped, past 8 hours, or idle past the idle timeout with every job finished; otherwise it still checks) and restores the conversation and the saved work ([details](#what-survives-when-a-job-ends)). |
| `ns status` | Lists your recent jobs and their state, with a COST column (`~$0.42`; `-` when unknown, while running, and for Kiro jobs), a TIME column (run time) and a WHY column for failed jobs. A `Today: $X across N jobs; M not priced` line sits under the table. Cost and time come from `result-live`, else `result.json`; the cost is an estimate from tokens. `ns logs` and `ns wait --report` print one cost line per job. It reads the job folders synced to S3 first and starts no microVM: a job with an exit code (`exit_code-live`, which the runtime puts to S3 when the job ends, else the `exit_code` file) is finished, otherwise it is `running` if its heartbeat (`heartbeat-live`, which the runtime puts to S3 every 60 seconds, else the `heartbeat` file) is under 90 seconds old and `stale` if not (the job stopped or the S3 copy is behind). A `stale` job whose session ns knows was stopped, or is past 8 hours, shows `stopped`, and so does one whose last heartbeat (or start time, when it has none) is more than 8 hours old, because no session lives that long. The S3 copy can lag the live state by a short time, so a job may briefly show an older state. If S3 can't be read (for example `AccessDenied`) or holds no job folders, ns says so in one line and asks the current session, or a short-lived one. ns asks a session only when S3 fails or a job recorded a moment ago has no S3 copy yet (images older than this change), even when a current session exists. `--running` and `--failed` keep only running jobs, or jobs that exited non-zero or stopped, among the ones listed. `--json` prints a JSON array on stdout and sends the progress notes (the "From the S3 copy" line, "No jobs yet", "No ... jobs among the latest ones") to stderr, so you can pipe it. Each element has the keys `id`, `state`, `mode`, `started_at`, `repo`, `summary` and `engine`, plus `exit_code`, `duration_s`, `cost_usd`, `cost_source`, `failure_code` and `failure_reason` (`null` when unknown), and `engine_unavailable` when the engine stopped the job. `state` is `running`, `stale`, `stopped` or `finished:N` (N is the exit code; the JSON keeps that form, the table shows `exit N`). The `--running` and `--failed` filters apply to the latest 20 jobs, and when nothing matches stdout is `[]`. Rows from the runtime that are malformed are skipped. |
| `ns wait JOB... [--timeout MIN] [--any] [--all-running] [--report [--tail N]]` | Blocks until the named jobs (last 4 characters, as in `ns logs`) have ended, and prints one row per job (last 4 characters, ID, state). It checks the S3 objects `ns status` reads (`exit_code-live`, else `exit_code`; `heartbeat-live`, else `heartbeat`) every 0.25 seconds for the first 10 seconds and then every 1 second, and starts no microVM. A session's job states are asked at most every 20 seconds, and never for a session ns knows is past 8 hours. Exits 0 only if every job exited 0, otherwise 1; 125 when no job failed but one was stopped (its session ended); 124 on timeout. A job counts as ended when it has an exit code, or when it is `stopped`: no exit code and either its session is one ns knows is stopped, or its heartbeat is older than 90 seconds and the session is no longer probably alive, or its heartbeat is older than 900 seconds (15 minutes). A `stale` job short of that is still waited for. `--any` returns as soon as one job has ended and exits 0 only if every job that ended exited 0. `--all-running` adds every job that `ns status` shows as `running` among the latest 20. `--timeout MIN` stops waiting after that many minutes, prints the rows and exits 124 (not 1, so a script can tell a timeout from a failure). Five failed S3 reads in a row stop the wait with an error. Ctrl+C exits 130; the jobs are never cancelled. `--report` prints once per job, as soon as it ends: its ID, exit code, the branch it pushed (read from its log, `-` when none), the first summary line and the last `--tail N` lines (default 20) of its final log (`output-final.log`, read from S3). `ns fan prompts.txt --wait [--report]` starts the jobs and then waits for them the same way (session left running; `--timeout MIN` applies; not combinable with `--stop-when-done`). |
| `ns cancel [job]` | Stops one job (default: the latest) and leaves the session and its other jobs running. It sends SIGTERM to the job's runner, which saves its work and records exit 143. If ns knows the job's session ended, it starts nothing and says so. If the job has already finished (its `exit_code` is in S3), it prints "had already finished" and starts nothing. |
| `ns whoami` | Prints the developer, GitHub user, AWS profile, Region, stack, bucket, runtime and current session ns will use. It reads local files only. |
| `ns migrate [--apply]` | Copies your settings folder `~/.kiro-remote` to the new `~/.nightshift` (`config.json`, `state.json`, `pool.json` and the rest; file modes kept; lock files and `.bad` files are not copied). Without `--apply` it only prints what it would copy. The old folder is never deleted or changed, except for a small `MIGRATED` note; a second run changes nothing. It refuses if `~/.nightshift/config.json` already exists and differs; any other file that already exists there and differs is kept, not overwritten. It makes no AWS calls: stack names, the bucket and the runtime are unchanged. Until `~/.nightshift` exists ns keeps using `~/.kiro-remote`; `KR_CONFIG_DIR` overrides both. |
| `ns completion bash` | Prints a tab-completion script for commands, options and the choice values of options, including the options of `ns admin <sub>`, `--help` and `--version` (`zsh` works too). Only an option followed by a space and its value completes, not the `=` form. Install it with `ns completion bash >> ~/.bashrc`. |
| `ns logs [job]` | Follows a job's output (`--no-follow` to just print it). It exits with the job's code, 125 for a job whose session ended before it finished. If the job has finished (its `exit_code` is in S3), ns prints `output-final.log` from S3 (the runtime writes it before the exit code, so it is complete) and starts no microVM. When the image has no `output-final.log`, ns falls back to `output.log`, which is synced separately and can lag by a short time: ns re-reads it every 0.5 seconds (9 seconds at most) until two reads agree. When the final log is a capped tail (only the last part of a very long log is kept), ns says so on stderr. A job still running, or an S3 read that fails, goes through the session as before (a current session, else a short-lived one). If ns knows the job's session ended (`ns stop`, or past 8 hours), it prints the S3 log if there is one and never starts a session. |
| `ns fetch <path> --job <job>` | Downloads files from a job's workspace, or from `/mnt/s3files/...`. ns refuses an archive that has a member with a `.git` path component (any case), here and in `ns exec --fetch`. See [Windows and macOS notes](#windows-and-macos-notes) for Git Bash and backslash paths. |
| `ns attach` | **Kiro engine only.** Live Kiro session in tmux (it starts kiro-cli, so it needs the Kiro engine; Claude jobs have no live session). Detach with Ctrl+B then D, and reattach with `ns attach`. |
| `ns stop` | Ends the session now, so it stops billing. If AWS rejects a locally recorded session ID as malformed, ns removes it from local state and says so |
| `ns stop --all` | Ends every session ns has recorded on this machine (see `ns sessions`), stopping up to 8 at a time (the per-session lines and the exit code are the same as when one at a time), prints one line per session, goes on when one fails, forgets the ones it ended, and exits non-zero if any could not be stopped. Can't be combined with `--session`. |
| `ns pool start N` | Starts N sessions in parallel (1 to 16) and warms each one: it runs a trivial job that creates the exec workspace for the current repository and, if the repository has `kr/pyproject.toml`, runs `uv sync` in `kr/`, so a later `ns exec` in that session skips the sync. A session that fails to warm is stopped and reported, and the command exits 1; if the stop fails too, the session stays in `ns sessions` and ns prints `ns stop --session <id>`. Ctrl+C stops the sessions that are not in the pool yet (exit 130). Pool membership and the repository each session was warmed for are kept in `pool.json` next to `state.json`. |
| `ns pool status` | Lists the pool sessions with age, idle time and `idle`, `busy` or `probably ended`. A session is busy while a job ns started on it has no exit code in S3, judged from the jobs saved on disk, so jobs recorded by another ns process count. A busy session stays in the pool until the 8 hour limit; only stopped or unknown sessions leave it. |
| `ns pool stop` | Stops every pool session, busy ones too (a running job ends with its session). A session whose stop failed stays in the pool list, so the next `ns pool stop` tries again. `ns pool start` and `ns pool status` refuse to run when `state.json` can't be read. `ns stop --all` stops them as well; `ns sessions` shows their mode as `pool`. |
| Using the pool | `ns shard`, `ns run --new-session` and `ns exec --new-session` take an idle, probably alive pool session first (`ns fan --new-session` spreads its jobs over the idle ones, at most 3 per session) and start a cold one (about 25 s) only when none is free. They prefer sessions warmed for the same repository. When your current session has probably ended and runs none of your jobs, `ns run` and `ns exec` also take an idle pool session instead. With too few idle sessions, `ns fan --new-session` starts new microVMs for the missing groups (all groups start in parallel, so each job group has its own microVM) and says which `ns pool start N` would make the next fan faster. `ns shard` takes sessions warmed for the current repository first, and releases a pool session as soon as its shard passed or failed, so a second run right after reuses it. A pool session whose shard did not finish cleanly is cancelled, removed from the pool and stopped. Idle pool sessions bill until the 1 h idle timeout or `ns pool stop`; the pool trades cost for speed. After each claim ns starts one detached background `ns pool start` that refills the pool to the size you last asked for (idle members plus warm-ups already requested, never above 16); a warm-up requested in the last 5 minutes counts as already there, so the top-up does not ask twice; its output goes to `pool-topup.log` next to `pool.json` (emptied when it passes 1 MB). Set `KR_POOL_TOPUP=0` to turn this off. When a pool exists, `ns shard` also adds a session it had to start cold to the pool instead of stopping it, but only when that shard passed (not when it failed), unless the pool is full or you pass `--keep-sessions`. |
| `ns sessions` | Lists the sessions ns started from this machine (run, exec, fan, or other: `ns attach`, `ns sh`, lookups) with their age and idle time. A session is marked `probably alive` when it was used less than the idle timeout (minus a 60 second margin) ago and started less than 8 hours ago; ns can't ask AWS, so this is an estimate. Sessions started by another machine, or before this version, are not listed. `ns sessions --json` prints a JSON array on stdout with the keys `id`, `mode`, `current`, `started`, `last_used` (Unix times), `age_seconds`, `idle_seconds` (both `null` when ns has no timestamps) and `probably_alive`; it prints `[]` when no session is recorded. |
| `ns doctor` | Works before you onboard too: it checks `git`, `aws`, your AWS login and Region and whether the base stack is visible, and ends with `Next: ns onboard`. After onboarding it ends with `Next: ns exec ...`, repeats the first failing fix, and warns when the `Owner` cost tag is inactive or the budget email subscription is still pending. Checks the AWS login, runtime, image, keys and token expiry, and says what to fix. It also lists one object under `s3://<bucket>/agents/users/<dev>/jobs/` (the place `ns status`, `ns logs` and `ns fetch` read job results from): `[FAIL]` on `AccessDenied`, `[warn]` on other errors. The probe is a list call, so it tests `s3:ListBucket`, not `s3:GetObject`. If Nightshift's `state.json` can't be read, it warns that it can't tell whether a session is still running. |
| `ns keys` | Replaces your GitHub token and, if you use Kiro, your Kiro key (no redeploy). If you set up only Claude, it offers to add Kiro. |
| `ns upgrade` | Moves your runtime to the latest agent image (`--image build-7` rolls back to a specific build). It waits until the stack update finishes (usually 4 to 5 minutes, approximate; it gives up after 60 minutes and says to check CloudFormation, and a throttled status call is retried), then up to 60 more seconds for the runtime to be READY on the new image before it says Done; `--no-wait` starts it, prints the stack name, target image and how to check, and returns. Ctrl+C while waiting does not stop the update. Check it with `ns doctor`. |
| `ns offboard` | Deletes your runtime and keys. If the stack was already deleted, it deletes a key provider only when it carries your `KrIdentity` tag (or an `Owner` tag equal to your name); otherwise it reports a problem, keeps your local settings and exits 1. |
| `ns sh "ls /mnt/s3files"` | Runs a raw shell command on the microVM (debugging) |
| `ns admin deploy-base` / `ns admin build-image` | Account setup, done once by a lead (see the [Deployment Guide](deployment-guide.md)) |

`ns run`, `ns resume` and `ns exec` also take `--bg` (start and return immediately). Closing the window, pressing Ctrl+C or losing the network never stops a job: watch it again with `ns logs`. If the log stream drops while `ns run`, `ns resume` or `ns logs` follows a job, ns reconnects with waits that grow up to 8 seconds and gives up after 20 failed attempts in a row (an attempt that received new output resets the count) or after 2 minutes of failed reconnects. It stops at once when you are offline, your AWS login expired or access is denied. `ns exec` and `ns sh` also open the connection again, up to 3 tries in total, when it fails before any of the command was sent, so nothing runs twice. Starting a stopped session retries timeouts and connection errors for up to 150 seconds. Jobs are named by their last four characters, as shown by `ns status`. If two jobs end in the same four characters, ns lists the candidates and asks for more characters (up to the full ID). New job IDs end in six random hex characters; older four-character IDs still work.

**Offline and login problems.** When AWS can't be reached, `ns` gives up after about 20 seconds (connections time out after 5 seconds) and prints one line, no traceback: offline or DNS failure, an expired SSO login (`aws sso login --profile P`), no credentials, a wrong Region, or a missing stack or runtime (`ns onboard`). Throttling and other transient errors are still retried. Jobs that already started keep running. See [ns exit codes](troubleshooting.md#ns-exit-codes) for what `ns` returns.

`ns run --new-session` starts a separate microVM and makes it the current session, so later jobs, `ns stop` and `ns attach` use it. The session you left is no longer tracked by ns; it ends at its idle timeout, or stop it with `ns stop --session SESSION_ID`. The job is saved in the local job list as soon as it is started, so `ns logs` and `ns status` find it.

`ns fan` jobs share one session, so they share its CPU and your engine's credits or Bedrock quota, and the session keeps billing until you run `ns stop`. Every prompt is checked before the first job starts. If starting a job fails part way, the jobs already started keep running and are listed. If the one-call start fails with an answer from the runtime, nothing was started and nothing is recorded. If the connection drops or times out, ns asks the session (`kr-remote status`, else the S3 copy) which jobs exist and records only those; jobs it can't confirm are recorded as `[unconfirmed]` and listed that way. After the 90 second "Couldn't start the command" timeout with no job started, ns starts the jobs one at a time on the same session. `ns exec` and `ns resume` record the job before starting it and drop the record again when the check shows it never started. With `--new-session` the fallback for older images reuses the new session instead of opening a second one. On a runtime image that has `kr-remote start-many`, `ns fan` wakes the session once and starts all jobs in one call; on an older image it starts them one by one.

### What `ns exec` sends

When your work tree is clean and HEAD is already on a remote-tracking branch, `ns exec` uploads nothing: it sends the commit id and the runtime fetches the commit from GitHub (an older runtime image, or a commit it can't fetch, gets the bundle below instead). Otherwise `ns exec` builds a git bundle of your committed work plus your uncommitted changes and untracked files that `.gitignore` does not exclude. It builds the bundle in a private temporary folder named `kr-bundle-*` (mode 0700) and removes it afterwards. New files (untracked, or staged with `git add`) are left out and listed in one line when they:

- are over 10 MB, would take the new files past 100 MB together, or are nested git repositories;
- have a secret-looking name: `.env*` (except `.env.example`, `.sample`, `.template`, `.dist`), `*.pem`, `*.key`, `*.p8`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.gpg`, `*.asc`, `*.ppk`, `*.kdbx`, `*.tfvars`, `id_rsa*` and other SSH keys (but not `id_*.pub`), `credentials*`, `secret.*` and `secrets.*`, `service-account*.json`, `kubeconfig*`, `.envrc`, `.pgpass`, `.boto`, `.s3cfg`, `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials`, `.htpasswd`, `.vault-token`, `terraform.tfstate*` and `*.tfstate`, `token.txt`, `token.json`, `token.yaml` (also `tokens.*`), `*-key.json` and `firebase-adminsdk-*.json`;
- sit in a `.aws`, `.ssh`, `.gnupg`, `.kube` or `.azure` folder, or are `.docker/config.json` (the rest of `.docker/` is sent);
- contain a private-key header (`-----BEGIN ... PRIVATE KEY-----`) an AWS access key ID (`AKIA...` or `ASIA...`) or a GitHub token (`ghp_...`, `github_pat_...`). ns reads the whole file, text or binary, in 1 MiB chunks that overlap by 512 bytes, so a match across a chunk boundary is found. Files over 10 MB are not read; they are left out by size. The scan runs at about 0.7 s per 100 MiB on the development VM. UTF-16 text is scanned with its NUL bytes removed.

Files already tracked by git are sent as before, including modified tracked files whose names look like secrets. For those, ns prints `kr: warning: tracked file X looks like a secret and its changes are being sent` on the progress stream. The list is a heuristic: a secret in a file with an ordinary name and no recognizable key is sent. Review `git status` before you run `ns exec` in a repository that holds secrets.

ns reads your remotes from `git config`, not from `git remote -v`, so `url.<base>.insteadOf` rewrites are not applied to the remote URLs ns sees. If the folder has no usable name and no GitHub remote, the job's repository name is `local/repo`.

### What survives when a job ends

When a `ns run` or `ns resume` job ends for any reason (success, failure, the 8 hour limit, `ns stop`), the runtime saves what it can before it records the exit code:

- **Work on a safety branch.** If the workspace has uncommitted changes (tracked or untracked, minus what `.gitignore` excludes) or commits that are not on your fork, the runner commits the changes on top of the current commit without touching the branch the agent used or the working tree, and pushes the result to your fork. The branch is `agent/<topic>-wip` when the agent was on `agent/<topic>` and that name is free (or only needs a fast-forward), otherwise `agent/safety-<job-id>`. The push is a plain push, never forced, and is checked by asking your fork for that exact branch. Other local branches with unpushed commits get `agent/safety-<job-id>-<n>`. A safety branch can contain files the agent created that `.gitignore` does not cover, so review it before you merge it. New untracked files are left off when they look like secrets (the same name list as `ns exec` above: `.env*` except `.env.example`, `*.pem`, `*.key`, `id_rsa*`, `credentials*`, `.npmrc`, `*.tfstate`, and so on; any file in a `.aws`, `.ssh`, `.gnupg`, `.kube` or `.azure` folder; and files that hold a private-key header, an AWS key id or a GitHub, Slack, Stripe, Google or GitLab token), are over 5 MB, or sit in `node_modules`, `.venv`, `venv`, `.pnpm-store`, `__pycache__` or a cache folder; `result.json` lists them under `skipped`. Changes to files git already tracks are always included. If your fork cannot be asked whether the work was pushed, every branch with new commits is treated as not pushed and saved. The whole end-of-job save has a 10-minute budget; each git call also has its own timeout.
- **`result.json`** in the job folder (`/mnt/s3files/jobs/<job-id>/result.json`, next to `output.log`): `status` (`clean`, `preserved`, `failed` or `skipped`), `branch` and `sha` of the safety branch, `reason` when the save failed (the commit then exists only on the session's disk, as `local_sha`), `exit_code`, `start_commit`, `began_at` and `ended_at` (unix times), `engine` (`claude` or `kiro`, the engine that ran the job), `model` (the `--model` value you gave, as typed, or `null` when you gave none) and `usage` (`cost_usd`, `cost_source`, `turns` and `duration_ms`; for a Claude job the runtime adds up the figures of every `[claude] result:` line in `output.log`, one per attempt when a throttle retry happened, `cost_source` is `reported` when a cost was found and `unknown` when not, and a field no line carried is `null`; a Kiro job has no figures, so all four are `null` and `cost_source` is `unknown`, never 0; the cost is the figure Claude Code reports, estimated from tokens, so it is approximate), `diff` (what the job committed since it started: `files`, `added`, `deleted`, `commits` and the newest commit's `subject`; absent when nothing was committed) and `counts` (counted over the whole `output.log` when the job ends: `tools`, `subagents`, `blocked`, `guard` with up to 10 distinct block messages as `msg`, `hint` and `count`, and `truncated` when only the first 64 MB was read) `phases` (seconds since the job started, numbers only: `accepted`, `cache`, `fetch_upstream`, `fetch_origin`, `worktree`, `engine_start`, `engine_end`, `push_check`, `safety_snapshot`, `conversation_save`, `final_puts`, `end`, plus `sh_start`, `sh_env_loaded`, `sh_github_joined`, `sh_key_fetched`, `sh_guard_installed`, `sh_steering_written` and `sh_exec` from `run.sh`; a phase that did not happen is absent, and an image older than this change has no `sh_*`) and `skipped` (files left off the safety branch). `ns logs` also shows one line `timing: prepare 2.1s, boot 3.4s, engine 7.4s, finish 5.2s` (prepare: until the workspace exists; boot: from starting `run.sh` to starting the engine; engine; finish: push check, safety snapshot and conversation save). `ns logs` shows the same result as a `work preserved: pushed refs/heads/...` or `error: could not preserve the work` line, and `ns office` shows that branch for the job, and the run time. `ns status` does not show it.
- **The exit code does not change.** Exit code 5 still means the agent's own branch was not pushed, even when the runner saved the commits on a safety branch. No new exit code exists. A job killed so hard that the runner itself dies (for example the microVM is lost) writes neither `result.json` nor a safety branch.
- **A Claude job's conversation** is saved the same way, to `claude-state/` in the job folder (only the files of this job's own project folder and session, with the same size limit and completion marker), so `ns resume` of a Claude job also works after the session ended.
- **Kiro engine: the conversation** is copied to `/mnt/s3files/jobs/<job-id>/kiro-state/` (the files under Kiro's `sessions`, `session-index` and `session-relationships` folders for the sessions this job created or resumed, up to 200 MB; sessions of other jobs that started in the same microVM meanwhile cannot be told apart and are copied too). Each folder is self-contained, so a chain of resumes keeps its history, and a `state-complete` marker is written last. It stays as long as the job folder (30 days) and holds your conversation text. Credentials, logs and settings are not copied.

`ns resume` uses these when the session that ran the job has ended: it says so, starts the follow-up in your current session (or a new one), restores the conversation files before the engine starts, and rebuilds the workspace at the same path from `result.json`: the safety branch, else the last commit of the job, else the commit the job started from. The agent's first message says what was restored. If the job left no `result.json`, the workspace is rebuilt from the repository's default branch and uncommitted work of that job is lost. If the conversation files are missing or Kiro cannot read them, Kiro starts a new conversation in the rebuilt workspace. Resuming in the same session is unchanged.

| Survives the end of the session | Does not survive |
| --- | --- |
| Pushed branches, including the safety branch | The workspace folder, `node_modules`, build output and anything else on the session's local disk |
| The job's output log, `result.json`, exit code | Files under `.gitignore` and files outside the repository (use `ns fetch` before the session ends) |
| The Kiro conversation files listed above, for 30 days after the job (jobs older than that are pruned) | Running processes, the agent's in-memory context beyond what Kiro writes to its conversation files, installed packages |

The conversation file layout is Kiro's own and was not verified against a live `ns resume` after a session ended; if Kiro cannot use the restored files, the rebuilt workspace and the safety branch are still there.

### What the guard blocks, and what to do instead

Every job, on both engines, runs under a guard hook that checks each tool call before it runs. A blocked call fails with exit code 2 and a message, and the agent usually picks another route. These are the blocks you will meet:

| Blocked | Do this instead |
| :------ | :-------------- |
| `git push` to `main`, `master` or `develop`, any force push, `git push --all` or `--mirror` | Push an `agent/*` branch to your fork and open the pull request from the compare link. |
| Edits to `.github/workflows/` | Describe the workflow change in the job's final message and make it yourself. |
| Any edit of `CLAUDE.md`, `AGENTS.md` or `CLAUDE.local.md` (at any depth), `.claude/` in a repository and `.mcp.json` | Edit these files on your laptop, push, and start the job again. The agent can read them. |
| Writes to `~/.kiro`, `~/.claude`, `/app`, `/opt/kr` and the repository's `.kiro/settings`, `hooks`, `steering` and `agents` | Change steering through the [Modification Guide](modification-guide.md). |
| Git settings that hide or redirect a push (`remote.*.push`, `push.*`, `alias.*`, `core.hooksPath` and most other keys), `git remote add`, `set-url`, `rename` and `remove` | Use the remotes the job already has. |
| Reading or writing `~/.aws`, `~/.ssh`, `~/.npmrc`, `~/.git-credentials`, `git credential`, `aws secretsmanager`, `aws bedrock-agentcore`, and dumping the environment | Put what the task needs in the prompt or the repository. The job's credentials are not for the agent to read. |
| `eval`, a bare shell reading a pipe, a decoded payload piped into a shell, a command word built by expansion | Write the command out, or run a script file from the repository. |
| A nested `claude` run with `--settings`, `--mcp-config`, `--dangerously-skip-permissions` and similar options | Run `claude` without those options. |

The guard is a heuristic safety net, not a permission boundary. The complete rule table is in [kiro/guard/README.md](../kiro/guard/README.md).

### Protecting existing tests

By default an agent may edit existing test files, because many tasks need to extend them. Add `--protect-tests` to `ns run`, `ns resume` or `ns fan` when the job must not touch them. `ns` records `protect_tests: true` in the job spec, the runtime exports `KR_GUARD_PROTECT_TESTS=1` to the agent, and the kr-guard hook then refuses `fs_write`, `str_replace` and shell edits to files that already exist and look like tests. New test files are still allowed. Without the flag the hook still blocks everything in the table above.

The flag does not stop these bulk routes, which can change tests without naming a test file: formatters (`black`, `isort`, `ruff format`, `prettier --write`, `cargo fmt`, `gofmt -w`), `git checkout .`, `git restore .`, `git reset --hard`, `git stash`, `git apply` and `patch`, `mv tests x`, `git rm -r tests`, `rsync` or `cp -r` into a test folder, snapshot updates (`pytest --snapshot-update`, `jest -u`, `cargo insta accept`) and a script that writes test files. Read the diff of the branch for test changes. `rm -rf tests` is blocked.

The flag is a safety net. The guard is a heuristic check that a determined shell trick can get around, so it is not a permission boundary. The hard controls are file permissions and server-side branch protection on your repository. Run the tests and read the diff either way. The flag applies only to the job it is given on: pass it again on `ns resume`.

## ns office

`ns office` opens a read-only page on your own machine that shows your recent jobs as characters in a pixel-art office. It reads the S3 copy of your job folders, so it never starts a session or a job. Details are in the [ns office reference](office.md).

### Start

```bash
ns office                      # random free port, opens your browser
ns office --port 8765 --no-browser
ns office --limit 60           # the newest 60 jobs instead of 30
```

- If no browser can be opened, `ns office` prints the URL and keeps serving. Press Ctrl+C to stop it.

### First screen

- **Header.** `ns office`, the developer, one button per state (`running`, `blocked`, `failed`, `done`, `stale`), `updated Ns ago`, the health chip, `?` and **More**. A state button filters to that state; click it again to clear.
- **Attention strip.** Shown only while a job is failed or blocked: one line per job with the reason, failed first, at most 5, then `+N more`. Click a line to open the job.
- **`?`** opens a five line legend of the places (below), the red numbers, the QA screen and the ops racks, then what a click does and the keys.
- **More** holds `Show timeline view` (or `Show office view`), `Notify me when a job ends`, `High contrast` and, when there are older jobs, `Load older jobs`.

![ns office in demo mode](media/office-demo.png)

### Where a job stands is its state

You read the office by place, not by colour. The role rooms stay, but there is no empty furniture: a desk exists only while a job runs at it.

| State | Where you find it |
| --- | --- |
| running | at a desk in the room of its role. The plate has an 8 px id and one neutral letter for the role: C ceo, B board, D dev, Q qa, R research, O ops |
| done | a box on the **DONE shelf** on the back wall, with the id and the run time. A blue chain on the box means the job has a branch or a pull request. The sign counts the boxes (`DONE 9`) and says `+N more` when the shelf is full |
| failed | the red **HELP DESK**, with why in words (`error`, `timeout`, `not pushed`, `cancelled`) and `N waiting` |
| blocked | the amber **GUARD** desk, in line, and `N waiting` |
| stale | asleep (`zZ`) at a grey night desk under the **STALE** sign: probably stopped |

- A job that changes state walks to its new place; nobody else moves, and nobody moves while a job panel is open. With reduced motion the move is instant.
- A room with nobody in it is dimmed and its sign stays lit. A small red number on a sign counts the jobs of that role that need a look.
- The QA lab screen shows the pass and fail counts of the newest job with test counts. The ops racks light one rack per AgentCore session that is probably up, and stay dark otherwise.
- With no job at all the lights are off except a lamp, a cat sleeps and one character waters the plants.
- Try it without jobs: open the page with `?demo=1&n=30` (any number from 0).

### Job panel

- Click a character, or a line of the strip, to open the panel: the job's summary, its state with a one-line reason and what to do, the branch with an `Open` link, how long it ran, the test counts and the live log.
- The copy row offers only what fits the state: `ns attach` and `ns cancel` for a running job, `ns logs` and `ns resume` otherwise, plus `summary` and `copy log`. The page never changes a job.

### Filters and keys

- **Filters.** The bar under the header filters by role, repo (when there is more than one), and text in the job ID, task and branch. Batch chips (`ns fan`, `ns flow`) filter to one batch.
- **Keys.** `j` and `k` open the next or previous job, `/` searches, `t` switches the timeline, `r` reads the job list now, Esc closes the menu, legend or panel.
- **Small screens.** Under about 700 px wide, a list of jobs replaces the canvas.

### Local only

- The server binds `127.0.0.1` and prints a URL with a random token; requests without it get 403. Nothing leaves your machine except the S3 reads. See the [security guide](security-guide.md#ns-office-local-web-page) for the limits and `KR_OFFICE_HIDE_TOKEN=1`.

## Choosing an engine

ns runs jobs with one of two engines. Both run in the same microVM with the same guard hook, and branches, `ns logs` and `ns office` work the same way. The differences are listed below the table: `ns attach` and the repository's `.kiro/` configuration are Kiro only, and the Claude engine reads less from the repository.

| | Claude Code on Amazon Bedrock | Kiro |
| --- | --- | --- |
| Default | Yes | No |
| Needs | Anthropic model access in Bedrock in your AWS account | Kiro Pro+ subscription and a Kiro API key |
| Authentication | The runtime's IAM role | The API key in Token Vault |
| Billed to | Your AWS account | Your Kiro plan |

```bash
ns engine                                   # which engine is used, and why
ns engine kiro                              # make kiro the default for later jobs
ns run "fix the failing test"               # now runs on Kiro
ns run --engine claude "..."                # one job on Claude
ns run --engine claude --model opus "..."   # one job on Claude, Opus
KR_ENGINE=kiro ns run "..."                 # the environment variable, for scripts
ns engine claude                            # back to claude as the default
```

- **`ns engine`** with no argument prints the engine in use and where it comes from: `$KR_ENGINE`, the `config.json` in the ns config folder (`~/.nightshift`, or the legacy `~/.kiro-remote` when that is the only one that exists, unless `KR_CONFIG_DIR` says otherwise), or the built-in default `claude`. `ns engine claude` or `ns engine kiro` saves the choice there and keeps the other settings; it needs `ns onboard` to have run.
- **Precedence for `ns run` and `ns fan`:** `--engine`, then `$KR_ENGINE`, then the saved default, then `claude`. An invalid `KR_ENGINE` or saved value is an error that names its source.
- **The default changed to claude.** If you never saved an engine, ns prints a one-time notice on stderr that the default is now claude and that `ns engine kiro` switches back. Job records from before engines existed count as kiro.
- **Which engines you set up.** `ns onboard` asks which engines you want. If you chose only claude, no Kiro key is stored, and `ns doctor` shows an info line instead of a failure for Kiro. Add Kiro later with `ns keys` and answer `y` to the Kiro question.
- **`--model` with Claude** takes `sonnet` (the default), `haiku` or `opus`, or the full model id of one of them. Any other value is refused before a job starts. With the Kiro engine, `--model` is the Kiro model.
- **`ns resume` keeps the engine** of the job it continues, because the conversation belongs to that engine. The saved default and `$KR_ENGINE` are ignored there. `ns resume JOB --engine OTHER [PROMPT]` is a handoff instead: see below.
- **`ns status`** shows a Claude job as `run/claude` (or `resume/claude`) in the MODE column. Kiro jobs show `run`.
- **The Claude engine runs `chat` and `resume` jobs only.** `ns attach` starts kiro-cli, so it needs Kiro.
- **What a Claude job reads from the repository.** Only the notes files `CLAUDE.md`, `.claude/CLAUDE.md` and `AGENTS.md` (the one in the repository root), in that order. Each file that exists, and is not a symbolic link, is added as its own part, and all of them share one budget of 20,000 bytes (a file that is cut off uses up the rest). They are added to the agent's instructions as project notes between markers, below the guard and git rules, which they can't override. `AGENTS.md` lets one file serve several agent tools. The Kiro engine gets the same notes too, but in the prompt of the job instead of its steering folder (see the Kiro sections below). Claude Code runs with `--setting-sources user` and `--strict-mcp-config`, and the image's managed settings turn `enableAllProjectMcpServers` off, so the repository's `.claude/` settings, hooks, agents and commands, and its `.mcp.json` MCP servers are ignored. Kiro reads `.kiro/steering`; Claude does not, so put context for Claude in `CLAUDE.md`, `AGENTS.md` or in the prompt.
- **Kiro credits.** A Kiro job has no dollar cap from ns: its credits are billed and capped in your Kiro account (app.kiro.dev), and the AWS budgets and `--max-usd` do not see them. `ns status` shows `-` as the cost of a Kiro job.
- **Spend cap.** Every Claude job runs with a budget in US dollars (`--max-budget-usd`) and at most 200 turns. `ns run --max-usd N` sets it for one job; without it the stack parameter `JobMaxUsd` applies (default 20; the runtime reads it as `KR_CLAUDE_MAX_USD`, and zero or a non-number is refused, never "unlimited"). A job that reaches the cap stops, still saves and pushes its work, and records `reason: budget-exceeded` in `result.json`. No handoff hint is printed for it. The cost is estimated from tokens, so the cap is approximate.
- **Throttling is retried.** A `ns run` or `ns resume` job that stops because the engine throttled it (`kiro-throttle` or `bedrock-throttle`: `ClientThrottleError`, `ThrottlingException`, `Too Many Requests`, HTTP 429, rate limit errors) is retried on the same engine, up to 3 times, with exponential backoff and full jitter (a random wait of up to 20 s, 40 s, 80 s, never over 3 min), if the job time limit leaves room. It is retried only when the failed attempt made no commits and changed no files in the workspace (checked with `git status` and HEAD); otherwise the job fails as before and the log says why. Each retry continues the same conversation and logs `[kr] engine throttled, retry N of 3 in S s`; `ns cancel` ends the wait. `KR_THROTTLE_RETRIES` in the runtime sets the count (0 turns it off, at most 10). Other reasons (credits, auth, quota, access), normal failures and `ns cancel` are never retried. `result.json` records `engine_retries`.
- **Time limit warning.** 30 and 10 minutes before a job's time limit the runtime writes a `[kr] warning: this job's time limit is in N minutes` line to `output.log` (so `ns logs` and `ns office` show it) and puts `time-limit-live` (`ends_at`, `warned`) to S3. `ns status` then adds a one-line note for a running job within 30 minutes of its limit. The limit itself is unchanged: the job is stopped (exit 124) and uncommitted work is saved to a safety branch.
- **The Kiro key stays with kiro-cli.** A Claude job never fetches `KIRO_API_KEY`. A Kiro job gives it only to the `kiro-cli` process.

### When an engine is unavailable

When a `ns run` or `ns resume` job ends with a non-zero exit and the end of its log shows that the engine itself stopped it, the runtime records the reason in `result.json` (`engine_unavailable`) and in S3 (`engine-unavailable-live`). The reasons are Kiro credits or monthly limit used up, Kiro throttling or a bad Kiro API key, and Bedrock throttling or overload (HTTP 503 or 529), a Bedrock quota, expired AWS credentials or no access to the Bedrock model. Only lines the engine itself wrote count (Claude's result error block, kiro-cli error lines), so text the agent printed or a tool returned does not trigger it. This is a text match on the log, not a check of your balance or quota.

- `ns status` shows `no credits`, `throttled`, `no auth`, `no quota` or `no access` in the STATE column and prints one hint line, `ns resume XXXX --engine claude` (or `kiro`) for the other engine. `ns wait` and `ns fan` print the same hint.
- In a foreground `ns run` or `ns resume` on a terminal, ns asks `Continue on OTHER? [y/N]`. With `--bg`, without a terminal, and in `ns fan`, it prints the hint only.
- **ns never switches engines on its own.** Nothing continues until you run the command or answer `y`.

**Handoff.** `ns resume JOB --engine OTHER [PROMPT]` starts a new job on the other engine in the same workspace and branch. It is a new conversation: the old one is not restored, because the formats differ. The new job gets the original prompt, a note that a previous agent stopped partway and why, and the last 30 lines of the old output; `PROMPT`, if given, is added. `spec.json` and `result.json` record `handoff_from`. A later plain `ns resume` of the new job continues on the new engine. The other engine must be set up: Kiro needs a key (`ns keys`), Claude needs Bedrock model access.

### Checking the setup

`ns doctor` reports each engine on its own lines:

- `Claude engine: Claude Code <version>` and `Claude engine access: Bedrock profile ... answered a one-token request` (one 1-token call on the default Sonnet profile). A failure here is a `[FAIL]` when claude is one of your engines and an info line otherwise.
- `Kiro engine: API key in Token Vault`, or `[FAIL] Kiro engine: no API key in Token Vault` when kiro is one of your engines. If you set up only claude, you get `[info] Kiro engine: not set up (no Kiro API key needed for claude)` and how to add it.

The runtime role gets the Bedrock permissions through `ns upgrade`. See [troubleshooting](troubleshooting.md#common-errors) and the [data residency table](security-guide.md#claude-engine-data-residency-iam-and-guard).

## Multi-agent workflows

Start with one `ns run` agent. Use several only when the work splits into parts that touch different files, each with its own test. The research behind this is in [agent-workflow-best-practices.md](research/agent-workflow-best-practices.md). The steps below are a convention that uses `ns fan` and `ns run`; `ns` does not enforce them. Only the 8-prompt limit of `ns fan` is enforced by code. [`ns flow`](flow.md) runs the same steps from one manifest, and there ns counts the fix rounds and jobs itself.

1. **Plan.** Write a plan yourself or with one `ns run` agent: the goal, decisions already made (interfaces, names), one task per worker with the files it may change, and the test command that proves each task.
2. **Work.** Put one task per line in a prompt file and start them with `ns fan tasks.txt --repo OWNER/NAME`. Each prompt should say its goal, the files it owns, the acceptance test and the decisions that are fixed. Each worker pushes its own `agent/*` branch.
3. **Check.** Fetch the branches (`git fetch fork`) and run the tests on each with `ns exec`. Test and lint output decides pass or fail, not the agent's own summary.
4. **Review.** Start one read-only reviewer per branch with `ns fan`. The prompt gives the task, the branch and the test command, and asks for findings that each name a file and a command that reproduces them. Drop findings that do not reproduce.
5. **Fix.** Send confirmed findings back to the worker's branch as a new `ns run --base agent/<name>`. Allow at most 3 rounds, and stop if the same failure repeats.
6. **Integrate.** Merge the branches into an `integration/*` branch yourself, run the full tests with `ns exec`, then open the PR.

Agents push only `agent/*` branches, and the steering in `kiro/steering/agent.md` asks them to check their own push with `git ls-remote` and to report failures instead of claiming success. Both are instructions to the model, not technical controls. Check `git ls-remote --heads fork 'agent/*'` yourself before you rely on a branch.

## Windows and macOS notes

- Progress lines go to stderr on macOS and Linux and to stdout on Windows, so Windows PowerShell 5.1 doesn't report `NativeCommandError`. Set `KR_PROGRESS=stdout` or `KR_PROGRESS=stderr` to choose. Errors always use stderr.
- `ns` switches its output to UTF-8, so Windows code pages don't break job output.
- `ns fetch` in Git Bash: Git Bash rewrites `/mnt/s3files/x` to `C:/Program Files/Git/mnt/s3files/x` before `ns` sees it. `ns` maps that Git path (also `C:\Program Files (x86)\Git\...`) back to `/mnt/s3files/x` without a warning. Any other drive-letter or UNC path (`D:\x`, `\\server\x`) fails with a hint to set `MSYS_NO_PATHCONV=1`, because the files are on the Linux runtime. Backslashes are changed to `/` only when the argument has a backslash and no `/` (`dir\file` becomes `dir/file`); a mixed or other path is sent as you typed it.
- Git bundles are binary, so line endings in your files reach the runtime unchanged. The repository's `.gitattributes` keeps `kiro/` files on LF when you clone on Windows with `core.autocrlf=true`.

## Browser testing

The image includes [Playwright CLI](https://github.com/microsoft/playwright-cli) and Chromium, so the agent can open a running app, click through flows and take screenshots. Google Chrome has no Linux arm64 build, so pass `--browser=chromium` to `playwright-cli open`. The steering file already tells the agent to.

## AWS access in the session

By default the runtime role has only what ns needs, so `aws` and `cdk` calls that reach AWS fail inside a session. `cdk synth` works offline; `cdk diff` does not. The credentials are the runtime role's, not your SSO login.

To let the agent look at your account, set the option when you onboard or upgrade:

```bash
ns onboard --aws-access view --profile <PROFILE> --region <REGION>
ns upgrade --aws-access view      # or --aws-access none to switch it off again
```

`ns upgrade` keeps the current setting when you leave the option out. The sessions that are already running pick up the change after `ns stop`.

- **`none` (default).** Use it when the work needs no AWS calls: builds, tests, `cdk synth`, code changes.
- **`view`.** Attaches the AWS managed policy `ViewOnlyAccess` (list and describe calls) and denies listing other developers' folders in the shared bucket. Use it when the agent must inspect existing resources, for example to find a VPC or a stack. It never allows creating, changing or deleting resources. It does not allow reading object contents, secrets, parameters or log events. Do not use it if the account holds resource names or configuration you do not want the agent, or anything it reads from the web, to see. See the [Security Guide](security-guide.md#aws-access-in-the-session).

## Cost guardrails

`ns onboard` prints a plan (account, Region, name, engines) and asks you to confirm on a terminal (`--yes` skips the question), and takes a wrong GitHub token up to 3 times before it stops and names the retry command. It stores your keys last, so a failed deploy leaves nothing half done and the command is safe to run again. It asks for a monthly budget (suggested 100 USD, `0` for none; a bad amount is asked again) and an alert email (the default is `git config user.email`), unless a budget is already set (it never resets one) or there is no terminal. You can also set them with options when you onboard or upgrade:

```bash
ns onboard --monthly-budget 100 --budget-email you@example.com
ns upgrade --monthly-budget 100 --budget-email you@example.com
ns upgrade --monthly-budget 0     # switch the guardrails off again
```

You need both options. `ns upgrade` keeps the current values when you leave them out, and takes one option alone if the other is already set. AWS sends a confirmation email to the address; accept it, or the alarm emails are not delivered.

- **Budget.** An AWS Budgets budget (USD per month) on resources tagged `Owner=<your name>`. It emails at 80% of the amount spent, at 100% spent and when the forecast passes 100%. `ns admin deploy-base` activates the `Owner` and `Project` cost allocation tags (if the account refuses, it prints the Billing console step for a lead), `ns doctor` warns while `Owner` is inactive, and AWS shows spend there after up to 24 hours.
- **Bedrock budget.** Off unless you set `--bedrock-budget USD` (the `BedrockBudgetUsd` parameter, on `ns onboard` and `ns upgrade`; it needs the alert email). It is not created from `--monthly-budget`. It is a monthly budget on the service Amazon Bedrock for the whole account, so it counts every developer and every Bedrock use, because Bedrock spend through inference profiles carries no `Owner` tag. It emails at 80% and at 100% spent (no forecast). `ns upgrade` keeps the value when the option is left out.
- **Only email.** Budgets and alarms never stop a job or a runtime. There is no hard spend cap; the per-job `--max-usd` limit is the only limit that stops a Claude job. Kiro credits are billed and capped in your Kiro account, not in AWS, so these budgets do not see them.
- **Daily alarm.** A CloudWatch alarm on the runtime's memory use (`MemoryUsed-GBHours`). It emails when the runtime uses 128 GB-hours or more in 24 hours (`ActivityAlarmGbHours`), about two thirds of one 8 GB session running all day (192).
- **Hourly alarm.** The same metric over one hour: 12 GB-hours or more (`ActivityAlarmHourlyGbHours`), so a runaway session is reported within about an hour. Both thresholds assume `--memory 8192`. New stacks get these defaults; `ns upgrade` keeps the values an existing stack has. The alert email is the `BudgetAlertEmail` stack parameter.

Per-job spend is capped separately, by `--max-usd` and `JobMaxUsd` (see [Choosing an engine](#choosing-an-engine)).

Neither stops the runtime. Use `ns stop` to end a session.

## Kiro engine only: repository MCP servers, agents and hooks

This section applies only when a job runs on the optional Kiro engine. For Claude jobs, put project context in `CLAUDE.md` or `AGENTS.md` (see [Choosing an engine](#choosing-an-engine)).

`ns run` and `ns exec` start from your repository, so commit the Kiro configuration there (only the Kiro engine reads it; Claude jobs ignore `.kiro/` and the repository's `.claude/` and `.mcp.json`):

- `.kiro/settings/mcp.json` for MCP servers.
- `.kiro/agents/<name>.json` for custom agents and their hooks.
- `.kiro/steering/` for steering (Kiro engine only; see the [Modification Guide](modification-guide.md)).

Uncommitted files are included by `ns exec`, but `ns run` sees only what is pushed to GitHub.

## What works on AgentCore (Kiro engine)

These checks were made with the Kiro engine. Checked inside sessions with kiro-cli 3.8.1, through `ns exec` running `/app/run.sh chat` and through a tmux session like `ns attach`:

- **MCP servers** from the project's `.kiro/settings/mcp.json`. A stdio server started with `npx` (`@modelcontextprotocol/server-everything`, its echo tool) and one started with `uvx` (`awslabs.aws-documentation-mcp-server`, `search_documentation`) both worked. MCP servers need outbound internet. Neither of these needed AWS credentials.
- **Hooks** in a custom agent: `agentSpawn`, `userPromptSubmit`, `preToolUse`, `postToolUse` and `stop` all fired. On first use kiro-cli upgrades the agent file to its V3 format and keeps a `.bak` copy.
- **Subagents.** The `general-task-execution` sub-agent works under the guard (ns installs an agent of that name with the same hook). Other built-in sub-agents are not guaranteed to be available under `--agent kr-guard`.
- **Reading image files** from disk, for example a PNG in the workspace.
- **Slash commands** in the interactive session: `/help`, `/tools`, `/model` (lists models), `/context` and `/spec` (reports "No specs found under .kiro/specs/" when there are none).
- **Build tools**: `cdk init app --language typescript` and `cdk synth` succeed offline, `uv init --python 3.12 && uv run` uses the preinstalled Python 3.12, and a native npm module (bcrypt) builds. The full tool list is in the [Architecture Deep Dive](architecture-deep-dive.md).

Not verified: pasting images from your laptop clipboard into `ns attach` (`/paste` reads the microVM's clipboard, not your laptop's), mouse support, Kiro Powers, and `kiro-cli --cloud`.

Not in the image, on purpose: Docker and Podman (they cannot run in the microVM; build container images in CodeBuild), Java, Go and Rust (the image is built for TypeScript, Node and Python work), `gh` (the agent opens no PRs; it prints a compare link) and `sudo`.

## Limitations

| Limit | What it means |
| --- | --- |
| No Docker | Container images cannot be built or run in a session. Build them in CodeBuild. |
| arm64 only | The machine is aarch64 (Amazon Linux 2023). Tools without an arm64 build do not run. |
| No root | The agent runs as user `agent` (uid 1000) with no `sudo`. |
| Local disk is temporary | Nothing on the session's local disk survives the session. Only `/mnt/s3files` does. `ns resume` still works after the session ended: the conversation is saved to shared storage and the workspace is rebuilt from the safety branch. See [What survives when a job ends](#what-survives-when-a-job-ends). |
| No inbound ports | Nothing can connect in. Use Playwright screenshots and `ns fetch` to see results. |
| No private networks | The runtime cannot reach a VPN, a private network or services running on your laptop. |
| Open outbound internet | Traffic leaves through the shared NAT gateway to any destination. |
| Engine access | Claude needs Anthropic model access in Bedrock in your AWS account. Kiro signs in with a Kiro API key, which needs a plan that allows API keys. |
| GitHub vs local files | `ns run` works on GitHub and sees only pushed code. `ns exec` sends your local changes. |
| Push check | After a `ns run` or `ns resume` job that would otherwise exit 0, `ns` checks every local branch and a detached HEAD for new commits. An `agent/*` branch must be on your fork under the same name and commit, and any other branch must be contained in some fork ref. If not, the log says so and the job exits with code 5, even if the agent claimed a push. A job that already failed keeps its own exit code. Jobs without new commits are not affected. Unpushed commits and uncommitted changes are also saved to a safety branch (see [What survives when a job ends](#what-survives-when-a-job-ends)). |
| Time limits | A job stops after 7 h 30 min by default (stack parameter `JobTimeoutSeconds`, at most 8 hours). A session lasts at most 8 hours and ends after 1 hour idle by default (`ns onboard --idle-timeout`). |
| AWS access | `none` by default; `view` is read-only. See [AWS access in the session](#aws-access-in-the-session). |
