# User Guide

How to use `kr` from a developer's laptop. Setup is in the [Deployment Guide](deployment-guide.md).

## First 15 minutes

1. Install `kr` (step 1 below).
2. Create the two keys (step 2) and run `kr onboard` (step 3, roughly 5 minutes).
3. In any git repository, run `kr exec "echo hi"`. It runs on your current files, uses no Kiro credits and prints `hi`.
4. Run `kr run "Explain what this repository does"`. When it ends, `kr logs` shows the output. A task that changes code ends with an `agent/*` branch on your fork and a compare link.
5. Run `kr stop` so the session stops billing. If a command misbehaves, run `kr doctor`.

Everything else is reference. The command table is in step 4 of the quick start, and the limits are at the end of this page.

## kr quick start

Your team lead has set up the account once (see [Setting up an account](deployment-guide.md#kr-setting-up-an-account-leads)). Then, on your laptop:

**1. Install** (needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and git; the repository is private, so git must be able to read it):

```bash
uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"
```

If you install from a fork, replace `UBC-CIC` with the fork's owner, or you get the upstream code.

**2. Get two keys:**

- A **Kiro API key** from [app.kiro.dev](https://app.kiro.dev). Your Kiro admin has to enable API keys, and they need a Pro+ plan.
- A **GitHub fine-grained token** on your own account. Limit it to the repositories the agent should push to (normally your forks), with Contents and Pull requests set to read and write, and everything else to no access.

**3. Set up your runtime** (roughly 5 minutes; every duration in this guide is approximate):

```bash
aws sso login --profile <PROFILE>
kr onboard --profile <PROFILE> --region <REGION>
```

`kr onboard` and `kr upgrade` stop before changing anything if the stack has `MaxLifetimeSeconds` below `JobTimeoutSeconds` + 1800 (edit the parameters in CloudFormation, see the [Deployment Guide](deployment-guide.md#change-the-maximum-lifetime-of-an-existing-runtime)). `kr onboard` also refuses a new name whose runtime name (prefix and name joined with `_`) another stack already uses; pick another `--name`. It asks for both keys with hidden input and stores them in AgentCore Token Vault. It then deploys your own runtime and runs `kr doctor` to check everything. Your settings go in `~/.kiro-remote/config.json`.

**4. Use it** from inside any git repository:

| Command | What it does |
|---------|--------------|
| `kr exec "npm test"` | Runs a command on your **current local changes**, uncommitted ones included, and streams the output. No AI, no Kiro credits. Its exit code is the command's. |
| `kr exec "npm run build" --fetch dist` | Same, then downloads `dist/` into the current folder |
| `kr run "Fix the flaky login test"` | Gives Kiro a task in a fresh copy of the repository from GitHub: it sees only what is pushed, not your local or uncommitted changes (use `kr exec` for those). Kiro pushes an `agent/*` branch to your fork and prints a link for opening the PR. |
| `kr fan prompts.txt` | Starts one background `kr run` per line of the file (`-` reads standard input), all with the same `--repo`, `--base` and `--model`, and prints the job IDs. Refuses an empty file, a blank line, or more than 8 prompts (`--max-jobs N` raises the limit; `0` or a negative number is a usage error from the argument parser, exit code 2). |
| `kr fan prompts.txt --stop-when-done` | After starting the jobs, waits until every job it started has an `exit_code` in S3 (the read `kr status` uses; no microVM is started, checked every 30 seconds), then stops the fan session; exits 1 if any job's `exit_code` is not 0. `--timeout MINUTES` stops waiting after that long (default 480; kr itself does not know the stack's job timeout, which is 7 h 30 min unless you set `JobTimeoutSeconds`). Ctrl+C, a timeout, five failed S3 reads in a row, or a failed stop leave the session running and print `kr stop --session ...`. It also leaves the session running if another job of this machine on the same session has no `exit_code` yet, and it never stops any other session. Jobs that can't be confirmed as started (`[unconfirmed]`) prevent the automatic stop. After the last `exit_code` it waits until 60 seconds have passed since that file was written (20 seconds when S3 gives no time) for the final log lines, then re-checks other jobs. A job with no `exit_code` and no heartbeat in S3 for 15 minutes, seen on two polls in a row, counts as dead only if the session agrees: kr then asks the session (`kr-remote status`, which may wake it) and a job it reports as running or finished is still waited for. If the session can't be reached, the S3 rule alone decides. A dead job makes kr stop waiting for it, leave the session running and exit 1; another job on the session with that state no longer blocks the stop. |
| `kr flow flow.yaml --repo OWNER/NAME` | Runs plan, work, test, review, fix and integrate from one manifest and prints a summary table. `--dry-run` checks the manifest and prints the plan and job count without starting anything. Fix rounds (default 2, at most 5) and jobs (8; `--max-jobs N` raises it) are counted by kr. See [kr flow](flow.md). |
| `kr office` | Opens a read-only local pixel-art office where each job is a character; click one for its live log. Shows the newest 30 jobs; `--limit N` (1 to 100) changes that. See [kr office](#kr-office). |
| `kr run --protect-tests "..."` | Same as `kr run`, and also asks the guard to block edits to existing test files for this job. Also accepted by `kr resume` and `kr fan`. See [Protecting existing tests](#protecting-existing-tests). |
| `kr run --role qa "..."` | Records the job's role (`ceo`, `board`, `dev`, `qa`, `research`, `ops`, or `judge` stored as `board`) for [kr office](#kr-office). Also accepted by `kr resume` and `kr fan`; in `kr fan` files a line can start with `<role>:`. |
| `kr resume "Also add a test"` | Follow-up in the same conversation (defaults to the last task; or `kr resume <job> "..."`). If the session that ran the job has ended, it starts a new one and restores the conversation and the saved work ([details](#what-survives-when-a-job-ends)). |
| `kr status` | Lists your recent jobs and their state. With no current session that is probably still running, it reads the job folders synced to S3 and starts no microVM: a job with an exit code (`exit_code-live`, which the runtime puts to S3 when the job ends, else the `exit_code` file) is finished, otherwise it is `running` if its heartbeat (`heartbeat-live`, which the runtime puts to S3 every 60 seconds, else the `heartbeat` file) is under 90 seconds old and `stale` if not (the job stopped or the S3 copy is behind). A `stale` job whose session kr knows was stopped, or is past 8 hours, shows `stopped`, and so does one whose last heartbeat (or start time, when it has none) is more than 8 hours old, because no session lives that long. The S3 copy can lag the live state by a short time, so a job may briefly show an older state. If S3 can't be read (for example `AccessDenied`) or holds no job folders, kr says so in one line and uses a short-lived session as before. With a current session it asks that session. `--running` and `--failed` keep only running jobs, or jobs that exited non-zero or stopped, among the ones listed. `--json` prints a JSON array on stdout and sends the progress notes (the "From the S3 copy" line, "No jobs yet", "No ... jobs among the latest ones") to stderr, so you can pipe it. Each element has the keys `id`, `state`, `mode`, `started_at`, `repo` and `summary`. The `--running` and `--failed` filters apply to the latest 20 jobs, and when nothing matches stdout is `[]`. Rows from the runtime that are malformed are skipped. |
| `kr cancel [job]` | Stops one job (default: the latest) and leaves the session and its other jobs running. It sends SIGTERM to the job's runner, which saves its work and records exit 143. If kr knows the job's session ended, it starts nothing. |
| `kr whoami` | Prints the developer, GitHub user, AWS profile, Region, stack, bucket, runtime and current session kr will use. It reads local files only. |
| `kr completion bash` | Prints a tab-completion script for commands, options and the choice values of options, including the options of `kr admin <sub>`, `--help` and `--version` (`zsh` works too). Only an option followed by a space and its value completes, not the `=` form. Install it with `kr completion bash >> ~/.bashrc`. |
| `kr logs [job]` | Follows a job's output (`--no-follow` to just print it). If the job has finished (its `exit_code` is in S3), kr prints `output.log` from S3 and starts no microVM; the copy can lag the live log by a short time. A job still running, or an S3 read that fails, goes through the session as before (a current session, else a short-lived one). If kr knows the job's session ended (`kr stop`, or past 8 hours), it prints the S3 log if there is one and never starts a session. |
| `kr fetch <path> --job <job>` | Downloads files from a job's workspace, or from `/mnt/s3files/...`. See [Windows and macOS notes](#windows-and-macos-notes) for Git Bash and backslash paths. |
| `kr attach` | Live Kiro session in tmux. Detach with Ctrl+B then D, and reattach with `kr attach`. |
| `kr stop` | Ends the session now, so it stops billing. If AWS rejects a locally recorded session ID as malformed, kr removes it from local state and says so |
| `kr stop --all` | Ends every session kr has recorded on this machine (see `kr sessions`), stopping up to 8 at a time (the per-session lines and the exit code are the same as when one at a time), prints one line per session, goes on when one fails, forgets the ones it ended, and exits non-zero if any could not be stopped. Can't be combined with `--session`. |
| `kr sessions` | Lists the sessions kr started from this machine (run, exec, fan, or other: `kr attach`, `kr sh`, lookups) with their age and idle time. A session is marked `probably alive` when it was used less than the idle timeout (minus a 60 second margin) ago and started less than 8 hours ago; kr can't ask AWS, so this is an estimate. Sessions started by another machine, or before this version, are not listed. `kr sessions --json` prints a JSON array on stdout with the keys `id`, `mode`, `current`, `started`, `last_used` (Unix times), `age_seconds`, `idle_seconds` (both `null` when kr has no timestamps) and `probably_alive`; it prints `[]` when no session is recorded. |
| `kr doctor` | Checks the AWS login, runtime, image, keys and token expiry, and says what to fix. It also lists one object under `s3://<bucket>/agents/users/<dev>/jobs/` (the place `kr status`, `kr logs` and `kr fetch` read job results from): `[FAIL]` on `AccessDenied`, `[warn]` on other errors. The probe is a list call, so it tests `s3:ListBucket`, not `s3:GetObject`. If kr's `state.json` can't be read, it warns that it can't tell whether a session is still running. |
| `kr keys` | Replaces your Kiro key and GitHub token (no redeploy) |
| `kr upgrade` | Moves your runtime to the latest agent image (`--image build-7` rolls back to a specific build). It waits until the stack update finishes (usually 4 to 5 minutes, approximate; it gives up after 60 minutes and says to check CloudFormation, and a throttled status call is retried); `--no-wait` starts it, prints the stack name, target image and how to check, and returns. Ctrl+C while waiting does not stop the update. Check it with `kr doctor`. |
| `kr offboard` | Deletes your runtime and keys. If the stack was already deleted, it deletes a key provider only when it carries your `KrIdentity` tag (or an `Owner` tag equal to your name); otherwise it reports a problem, keeps your local settings and exits 1. |
| `kr sh "ls /mnt/s3files"` | Runs a raw shell command on the microVM (debugging) |
| `kr admin deploy-base` / `kr admin build-image` | Account setup, done once by a lead (see the [Deployment Guide](deployment-guide.md)) |

`kr run`, `kr resume` and `kr exec` also take `--bg` (start and return immediately). Closing the window, pressing Ctrl+C or losing the network never stops a job: watch it again with `kr logs`. If the log stream drops while `kr run`, `kr resume` or `kr logs` follows a job, kr reconnects with waits that grow up to 8 seconds and gives up after 20 failed attempts in a row (an attempt that received new output resets the count). `kr exec` and `kr sh` also open the connection again, up to 3 tries in total, when it fails before any of the command was sent, so nothing runs twice. Starting a stopped session retries timeouts and connection errors for up to 150 seconds. Jobs are named by their last four characters, as shown by `kr status`. If two jobs end in the same four characters, kr lists the candidates and asks for more characters (up to the full ID). New job IDs end in six random hex characters; older four-character IDs still work.

`kr run --new-session` starts a separate microVM and makes it the current session, so later jobs, `kr stop` and `kr attach` use it. The session you left is no longer tracked by kr; it ends at its idle timeout, or stop it with `kr stop --session SESSION_ID`. The job is saved in the local job list as soon as it is started, so `kr logs` and `kr status` find it.

`kr fan` jobs share one session, so they share its CPU and your Kiro credits, and the session keeps billing until you run `kr stop`. Every prompt is checked before the first job starts. If starting a job fails part way, the jobs already started keep running and are listed. If the one-call start fails with an answer from the runtime, nothing was started and nothing is recorded. If the connection drops or times out, kr asks the session (`kr-remote status`, else the S3 copy) which jobs exist and records only those; jobs it can't confirm are recorded as `[unconfirmed]` and listed that way. After the 90 second "Couldn't start the command" timeout with no job started, kr starts the jobs one at a time on the same session. `kr exec` and `kr resume` record the job before starting it and drop the record again when the check shows it never started. With `--new-session` the fallback for older images reuses the new session instead of opening a second one. On a runtime image that has `kr-remote start-many`, `kr fan` wakes the session once and starts all jobs in one call; on an older image it starts them one by one.

### What `kr exec` sends

`kr exec` builds a git bundle of your committed work plus your uncommitted changes and untracked files that `.gitignore` does not exclude. It builds the bundle in a private temporary folder named `kr-bundle-*` (mode 0700) and removes it afterwards. New files (untracked, or staged with `git add`) are left out and listed in one line when they:

- are over 10 MB, would take the new files past 100 MB together, or are nested git repositories;
- have a secret-looking name: `.env*` (except `.env.example`, `.sample`, `.template`, `.dist`), `*.pem`, `*.key`, `id_rsa*` and other SSH keys, `credentials*`, `.npmrc`, `.pypirc`, `.netrc`, `terraform.tfstate*`, `token.txt`, `token.json`, `token.yaml` (also `tokens.*`), `*-key.json` and `firebase-adminsdk-*.json`;
- sit in a `.aws`, `.ssh`, `.gnupg` or `.kube` folder, or are `.docker/config.json` (the rest of `.docker/` is sent);
- contain a private-key header (`-----BEGIN ... PRIVATE KEY-----`) an AWS access key ID (`AKIA...` or `ASIA...`) or a GitHub token (`ghp_...`, `github_pat_...`). kr reads the whole file, text or binary, in 1 MiB chunks that overlap by 512 bytes, so a match across a chunk boundary is found. Files over 10 MB are not read; they are left out by size. The scan runs at about 0.7 s per 100 MiB on the development VM. UTF-16 text is scanned with its NUL bytes removed.

Files already tracked by git are sent as before, including modified tracked files whose names look like secrets. For those, kr prints `kr: warning: tracked file X looks like a secret and its changes are being sent` on the progress stream. The list is a heuristic: a secret in a file with an ordinary name and no recognizable key is sent. Review `git status` before you run `kr exec` in a repository that holds secrets.

kr reads your remotes from `git config`, not from `git remote -v`, so `url.<base>.insteadOf` rewrites are not applied to the remote URLs kr sees. If the folder has no usable name and no GitHub remote, the job's repository name is `local/repo`.

### What survives when a job ends

When a `kr run` or `kr resume` job ends for any reason (success, failure, the 8 hour limit, `kr stop`), the runtime saves what it can before it records the exit code:

- **Work on a safety branch.** If the workspace has uncommitted changes (tracked or untracked, minus what `.gitignore` excludes) or commits that are not on your fork, the runner commits the changes on top of the current commit without touching the branch the agent used or the working tree, and pushes the result to your fork. The branch is `agent/<topic>-wip` when the agent was on `agent/<topic>` and that name is free (or only needs a fast-forward), otherwise `agent/safety-<job-id>`. The push is a plain push, never forced, and is checked by asking your fork for that exact branch. Other local branches with unpushed commits get `agent/safety-<job-id>-<n>`. A safety branch can contain files the agent created that `.gitignore` does not cover, so review it before you merge it. New untracked files are left off when they look like secrets (`.env*` except `.env.example`, `*.pem`, `*.key`, `id_rsa*`, `credentials*` and similar), are over 5 MB, or sit in `node_modules`, `.venv`, `venv`, `.pnpm-store`, `__pycache__` or a cache folder; `result.json` lists them under `skipped`. Changes to files git already tracks are always included. If your fork cannot be asked whether the work was pushed, every branch with new commits is treated as not pushed and saved. The whole end-of-job save has a 10-minute budget; each git call also has its own timeout.
- **`result.json`** in the job folder (`/mnt/s3files/jobs/<job-id>/result.json`, next to `output.log`): `status` (`clean`, `preserved`, `failed` or `skipped`), `branch` and `sha` of the safety branch, `reason` when the save failed (the commit then exists only on the session's disk, as `local_sha`), `exit_code`, `start_commit`, `began_at` and `ended_at` (unix times), `diff` (what the job committed since it started: `files`, `added`, `deleted`, `commits` and the newest commit's `subject`; absent when nothing was committed) and `counts` (counted over the whole `output.log` when the job ends: `tools`, `subagents`, `blocked`, `guard` with up to 10 distinct block messages as `msg`, `hint` and `count`, and `truncated` when only the first 64 MB was read) and `skipped` (files left off the safety branch). `kr logs` shows the same result as a `work preserved: pushed refs/heads/...` or `error: could not preserve the work` line, and `kr office` shows that branch for the job, and the run time. `kr status` does not show it.
- **The exit code does not change.** Exit code 5 still means the agent's own branch was not pushed, even when the runner saved the commits on a safety branch. No new exit code exists. A job killed so hard that the runner itself dies (for example the microVM is lost) writes neither `result.json` nor a safety branch.
- **Kiro's conversation** is copied to `/mnt/s3files/jobs/<job-id>/kiro-state/` (the files under Kiro's `sessions`, `session-index` and `session-relationships` folders for the sessions this job created or resumed, up to 200 MB; sessions of other jobs that started in the same microVM meanwhile cannot be told apart and are copied too). Each folder is self-contained, so a chain of resumes keeps its history, and a `state-complete` marker is written last. It stays as long as the job folder (30 days) and holds your conversation text. Credentials, logs and settings are not copied.

`kr resume` uses these when the session that ran the job has ended: it says so, starts the follow-up in your current session (or a new one), restores the conversation files before Kiro starts, and rebuilds the workspace at the same path from `result.json`: the safety branch, else the last commit of the job, else the commit the job started from. The agent's first message says what was restored. If the job left no `result.json`, the workspace is rebuilt from the repository's default branch and uncommitted work of that job is lost. If the conversation files are missing or Kiro cannot read them, Kiro starts a new conversation in the rebuilt workspace. Resuming in the same session is unchanged.

| Survives the end of the session | Does not survive |
| --- | --- |
| Pushed branches, including the safety branch | The workspace folder, `node_modules`, build output and anything else on the session's local disk |
| The job's output log, `result.json`, exit code | Files under `.gitignore` and files outside the repository (use `kr fetch` before the session ends) |
| The Kiro conversation files listed above, for 30 days after the job (jobs older than that are pruned) | Running processes, the agent's in-memory context beyond what Kiro writes to its conversation files, installed packages |

The conversation file layout is Kiro's own and was not verified against a live `kr resume` after a session ended; if Kiro cannot use the restored files, the rebuilt workspace and the safety branch are still there.

### Protecting existing tests

By default an agent may edit existing test files, because many tasks need to extend them. Add `--protect-tests` to `kr run`, `kr resume` or `kr fan` when the job must not touch them. `kr` records `protect_tests: true` in the job spec, the runtime exports `KR_GUARD_PROTECT_TESTS=1` to the agent, and the kr-guard hook then refuses `fs_write`, `str_replace` and shell edits to files that already exist and look like tests. New test files are still allowed. Without the flag the hook still blocks pushes to `main`, `master` and `develop`, force pushes and edits to `.github/workflows`.

The flag is a safety net. The guard is a heuristic check that a determined shell trick can get around, so it is not a permission boundary. The hard controls are file permissions and server-side branch protection on your repository. Run the tests and read the diff either way. The flag applies only to the job it is given on: pass it again on `kr resume`.

## kr office

`kr office` serves a small local web page that shows your recent jobs as characters in a pixel-art office. A job is a character at a desk, the subagents it starts appear as small interns next to it, and clicking a character opens a side panel with its live log. It lists the newest 30 jobs; folders under `jobs/` whose names are not job IDs are ignored.

```bash
kr office                      # random free port, opens your browser
kr office --port 8765 --no-browser
kr office --limit 60           # the newest 60 jobs instead of 30
```

- **Read-only.** It never starts a session, a job or a microVM. It reads the S3 copy of your job folders (`spec.json`, `exit_code-live`, `exit_code`, `heartbeat-live`, `heartbeat`, `started_at`, `output.log`, `log-tail-live` and `result.json`), so what you see can lag the live job by a few seconds. The job list is cached for 5 seconds (20 seconds while no job is running) and the page polls every 5 seconds while a job is running or blocked and every 20 seconds otherwise, so a job started from the terminal can take up to 20 seconds to show; the key `r` reads the list at once. Extra browser tabs share one job-list read. The list answers with an `ETag`, and the page asks with `If-None-Match`, so an unchanged list is a 304 with no body; a prompt that only repeats the summary is not sent. The job folders are listed in full on the first read and then once an hour; in between, only folders from the last 7 days are listed, so a job whose id is older than that shows up within an hour. Log reads are cached for 60 seconds only once a job has finished, so an open panel on a running job reads S3 on every poll; the live copy `log-tail-live` is asked for at most every 10 seconds, and the exit code the job list already read is reused instead of read again. A tab that is hidden stops polling, unless you turned notifications on: then it polls every 30 seconds. If S3 fails for one job, the list still loads and that job shows an `error` field (in its panel and as `!` on its note); a failed listing is still an error banner. Besides S3, it reads your local `state.json` (the sessions `kr` recorded) for the idle-session hint below; AWS is not asked for anything else.

If no browser can be opened, `kr office` prints the URL and a note and keeps serving; open the URL yourself.

- **Read-only.** It never starts a session, a job or a microVM. It reads the S3 copy of your job folders (`spec.json`, `exit_code-live`, `exit_code`, `heartbeat-live`, `heartbeat`, `started_at`, `output.log`, `log-tail-live` and `result.json`), so what you see can lag the live job by a few seconds. The job list is cached for 5 seconds and the page polls every 5 seconds, so extra browser tabs share one job-list read. Log reads are cached for 60 seconds only once a job has finished, so an open panel on a running job reads S3 on every poll. A tab that is hidden stops polling, unless you turned notifications on: then it polls every 30 seconds. If S3 fails for one job, the list still loads and that job shows an `error` field (in its panel and as `!` on its note); a failed listing is still an error banner. Besides S3, it reads your local `state.json` (the sessions `kr` recorded) for the idle-session hint below; AWS is not asked for anything else.
- **Hiding the token (`KR_OFFICE_HIDE_TOKEN=1`).** With this variable set, `kr office` prints and opens `http://127.0.0.1:PORT/open/<one-time ticket>` instead of the token URL. The ticket works once: the server answers it with the cookie described below and a redirect to `/`, so the URL that is printed, opened and kept in the browser history holds no token that is still valid after the first use. Without the variable the output is the token URL described next.
- **Local only.** The server binds `127.0.0.1` and prints a URL with a random token (`http://127.0.0.1:PORT/?token=...`). At most 32 requests are handled at the same time; further connections wait. Pages and API calls without the token get 403 (files under `/static/` need no token), and so do requests whose `Host` header is not `127.0.0.1:PORT` or `localhost:PORT` and requests with `Sec-Fetch-Site: cross-site` or `same-site`. The page removes the token from the address bar after it loads and keeps it in memory, but it is also in the page source and in the cookie; the server also sets an `HttpOnly`, `SameSite=Strict` cookie so a reload without the token still opens the page. API calls still need the token header. Responses carry a Content-Security-Policy (one script, the page's own `/static/office.js`, allowed by a per-response nonce, and the page's style with the same nonce, so no inline styles; no other sources; `/static/index.html` returns 404 and the page is served only at `/`), `X-Frame-Options: DENY` and `Cross-Origin-Resource-Policy: same-origin`. The server closes the connection after a non-GET request, drops a connection whose request line and headers have not arrived in full after 10 seconds (and one that is silent for 15 seconds), closes a new connection at once, instead of waiting, when 32 requests are already running and queues at most 16 pending connections. Press Ctrl+C to stop it.
- **Roles.** Each job has a role that decides where its character sits: `ceo` (planner, orchestrator), `board` (reviewers and judges, who sit as a board of directors), `dev` (worker), `qa` (tester, verifier), `research` (investigations and probes) and `ops` (`kr exec` command runner). Set it with `--role` on `kr run`, `kr resume` and `kr fan`; `judge` is accepted and stored as `board`. A job with no role gets one inferred from its prompt or command text (see below); the API reports `role_source` as `set` or `inferred`.
- **Inferred roles.** Without a role, `kr exec` jobs are `ops`. Other jobs are matched case-insensitively against the prompt, and the first match wins: `board` for the whole words review, reviewer, judge, council, audit or critique (and their plain forms such as reviewing or audits); `ceo` for plan, planner, planning, orchestrate, orchestration, coordinate or integrate and their forms; `qa` for smoke test, verify, verification, qa or test suite; `research` for research, probe, investigate, assess or survey and their forms. Whole words only, so "preview" is not `board` and "explanation" is not `ceo`; otherwise `dev`. To choose the role yourself, pass `--role` (or a `<role>:` prefix in `kr fan`); a role set that way is never overridden.
- **Task whiteboard and PR board.** The office page lists each job's task on a whiteboard and its pull request on a PR board. They use two fields per job read from the last 16 KB of its log, and for a longer log also from its first 8 KB (read once per job; a link in the last 16 KB wins): `branch`, the `agent/*` branch it pushed (from `refs/heads/agent/...` in `git ls-remote` output, else from a compare or `pull/new` link), and `links`, the last `https://github.com` compare or `pull/new` URL and the last `pull/<number>` URL, each `null` when absent. Only links to the job's own repository or your fork are used (compared case-insensitively), so a link to another repository in the log never becomes the Open button. A link with a `.` or `..` path segment (also written `%2e`) is ignored, because a browser would resolve it to another repository. Text from the job (prompt, log, panel fields) is shown with bidirectional, zero-width and control characters replaced by `\uXXXX` escapes. The links and state come from files the job itself can write, so check the repository on the compare page before you open a PR. The button names its target (`Open owner/repo pr` or `compare`) and its tooltip holds the full URL. When you start `kr office` inside a git repository with GitHub remotes, a link to a repository that is not one of those remotes is shown as plain text `unverified link to owner/repo` and is not clickable; outside a repository (or with an older client) every link is clickable and only the target name warns you. A branch name read from a `refs/heads/agent/...` line is not filtered by repository. kr never opens a PR; you open it from the compare link.
- **Live log tail.** The mounted `output.log` reaches S3 only after it has stopped changing for about a minute, so a running job's log would show nothing new. While a job runs, `kr-remote` also puts the last 64 KB of the log to S3 as `log-tail-live` (every 60 seconds, only when the log grew, and once more when the job stops). The office uses it for a running job's activity, tool counts and last line, and for the log panel, which then says `live copy of the log, updated about once a minute`. If more than 64 KB was written between two reads, the panel inserts an `output skipped` line. Once the mounted log is as long, or 5 minutes after the job ended, the mounted log is used again. A runtime image without this feature shows the old behaviour.
- **Result and timing.** For a finished job the office reads `result.json`. It takes the branch from it (see below) and offers a compare link on your fork (marked `from result.json` in the panel) when the log has no compare link. The panel also shows `running for` (or `ran for`, with `~` when the end is estimated from the last heartbeat because there is no `ended_at` in `result.json`), the heartbeat age of a running job, the batch, and the saved-work status. A failed job's pin shows what the exit code means (`143 cancelled`, `5 not pushed`, `124 timeout` and so on); the panel gives the long form.
- **Stale jobs and clocks.** A job with no `exit_code` and no heartbeat for 90 seconds is `stale`. Its clock stops at the last heartbeat (`~`, `ran until last heartbeat`) and the panel says it has probably stopped; the office cannot check the process, so this is a guess. Heartbeat age is measured with S3's own clock (the reply's `Date` header against the heartbeat object's `LastModified`), so a wrong clock on your machine does not change it. If those headers are missing it uses your clock. When `result.json` exists it decides the branch (the safety branch of a `preserved` result, else `head_branch` unless the save failed); the log's branch is used only without one, and not for exit code 5. Test counts (`tests` in the panel) come only from lines that report `passed` or `failed`. To save S3 reads, a stale job older than 10 minutes without a heartbeat and a finished job are not read again on every poll, and the log panel of a quiet stale job polls up to every 15 seconds.
- **Filters and batches.** The bar under the header filters the whiteboard and the PR board by role, state (running, blocked, done, failed, stale), repository, batch, or text in the job ID, task and branch. Characters that do not match fade out. `kr fan` puts the label `fan <6 characters>` and `kr flow` the label `flow <name>` in each job's spec; other jobs have no batch.
- **Notifications.** The `notify` button (off by default) asks the browser for permission, then shows a notification when a job finishes, fails or gets blocked while the tab is in the background. It names only the role, the short job ID and the state. The tab title always carries the counts, for example `(2 running, 1 failed) kr office`. The choice is the only thing stored in the browser's `localStorage` (one key; no token or job data).
- **Log panel and copy buttons.** `pause` freezes the view (the log is still collected), `tools only` keeps tool calls, guard blocks and `kr:` lines, `wrap` turns line wrapping off, and `copy log` copies the kept text (between 300,000 and 400,000 characters at most). The panel also copies `kr cancel <id>` and `kr resume <id> "what to do next"`; the page itself never changes a job.
- **Animation.** The canvas is drawn at most 30 times a second, and 10 times a second when no job runs and nobody walks.
- **Health card.** A line under the filters shows each recorded session that is probably still up (age, idle time, `ends at 8 h` in its last hour), how many jobs run, and how many running jobs have a heartbeat older than 75 s. It uses the local `state.json` and the loaded jobs only; it does not ask AWS and does not match jobs to sessions (the spec does not record the session). There is no "no log growth" warning yet.
- **Counts and parent job.** `tools`, `sub-agents` and `blocked` in the panel are labelled `in the log tail`: they count the last 16 KB of the log, not the whole job. `continues job` is a button that opens the parent when it is in the loaded list (with its state, repo and branch), and says `not in the loaded list` otherwise.
- **Batch chips and timeline.** Under the filters, one chip per `kr fan` or `kr flow` batch shows its progress (`flow release: 5 of 8 done, 1 failed`) and filters to that batch when clicked. The counts cover only the jobs the page has loaded: when older jobs exist that are not loaded, the chip says `of at least N`, and a label whose jobs started more than 8 hours apart gets `(label reused?)` because two runs probably share it (the spec has no unique batch id yet). The `timeline` button swaps the office for one bar per job from its start to its end (running jobs end now), coloured by state; click a row to open its panel. The office is not drawn while the timeline is shown.
- **Shareable view.** The address hash holds the filters, the timeline view and the open job, for example `#state=failed&view=timeline&job=<job id>`, so a reload or a copied address (on the same machine or through a port-forward) opens the same view. The page checks every value when it reads it; a job that is not in the list is ignored. The token is never part of it.
- **Older jobs.** When more jobs exist than are listed, the header says `showing 30 of 212 jobs` and `load older jobs` adds 30 at a time, up to 100. Each job costs several S3 reads per poll, so the page asks for more only when you click.
- **Keys.** `1` to `9` open the numbered jobs (only jobs that match the filters are numbered), `j` and `k` open the next or previous matching job, `/` goes to the search field, `t` switches the timeline and `r` reads the job list now. They do nothing while a field has focus. Escape in a field clears or leaves it; with focus elsewhere it closes the panel.
- **Old data and empty states.** If the API fails for more than 15 seconds, the office and timeline are dimmed, the tab title starts with `(stale)` and the banner says how old the data is. With no jobs, the page says to start one with `kr run`; `clear filters` resets all filters. The timeline says how many jobs it leaves out.
- **Log search and summary.** The log search finds plain text (not a pattern, case-insensitive) in the part of the log the page holds, which is the newest part of a long log. It highlights up to 1000 hits and steps through them with `next` and `prev`. `copy summary` copies a short Markdown summary of the job (not the full prompt).
- **Details in the panel and on the PR board.** The panel also shows the model, the base branch, the job it continues (`kr resume`), the changes the job committed (`5 files, +120 -30, 3 commits` and the last commit subject, from `result.json`), the test counts from the last pytest or jest summary line in the log, the last `kr-guard` block with its reason, the names of the sub-agents (at most five) and the last `error:` line. The PR board shows the size of the change and the test counts on each pin.
- **Counts, guard blocks, statistics and next steps.** For a finished job whose `result.json` has `counts` (needs `kr admin build-image` and `kr upgrade`), the panel's `tools`, `sub-agents` and `blocked` rows count the whole log, list each guard block message with how often it happened and the guard's hint, and say `(whole log)`. Without `counts` (older runtimes, and every running job) the numbers come from the last 16 KB of the log and the row says so; they can drop as the log grows. A batch chip adds the guard blocks of its jobs and says how many jobs were counted from the log tail only. A line under the filters shows, for the finished jobs in the list, the successes per role and the median and longest run time (jobs with an estimated end are not timed and are named). A failed job's panel adds a `what to do` row for its exit code (taken from the exit code table in the troubleshooting guide) and the `reason` from `result.json` when there is one. Not done: guard blocks are not clickable, there is no batch wall time, and the pins show no next step.
- **Idle-session hint.** When no job is running or blocked and `kr` has a session recorded that is probably still up (the same estimate as `kr sessions`), a banner says so, with how long it has been idle and `kr stop --all`. It reads your local `~/.kiro-remote/state.json` once per poll, so it is an estimate, and it asks AWS nothing.
- **Expired login.** When AWS rejects the login or the token has expired, the banner shows the fix (`aws sso login --profile <profile>`) instead of a bare status.
- **Role prefixes in `kr fan` files.** A line may start with `<role>:` (any role name or `judge`) to set that line's role. The prefix is removed from the prompt and overrides `--role`. For example `qa: Run the full suite and report failures` or `judge: Review branch agent/x against the task`.
- **What a character does.** `thinking`, `tool`, `subagent`, `blocked` (a kr-guard block in the last 5 log lines), `done` (exit 0) or `failed`, worked out from the last 16 KB of the log.

## Multi-agent workflows

Start with one `kr run` agent. Use several only when the work splits into parts that touch different files, each with its own test. The research behind this is in [agent-workflow-best-practices.md](research/agent-workflow-best-practices.md). The steps below are a convention that uses `kr fan` and `kr run`; `kr` does not enforce them. Only the 8-prompt limit of `kr fan` is enforced by code. [`kr flow`](flow.md) runs the same steps from one manifest, and there kr counts the fix rounds and jobs itself.

1. **Plan.** Write a plan yourself or with one `kr run` agent: the goal, decisions already made (interfaces, names), one task per worker with the files it may change, and the test command that proves each task.
2. **Work.** Put one task per line in a prompt file and start them with `kr fan tasks.txt --repo OWNER/NAME`. Each prompt should say its goal, the files it owns, the acceptance test and the decisions that are fixed. Each worker pushes its own `agent/*` branch.
3. **Check.** Fetch the branches (`git fetch fork`) and run the tests on each with `kr exec`. Test and lint output decides pass or fail, not the agent's own summary.
4. **Review.** Start one read-only reviewer per branch with `kr fan`. The prompt gives the task, the branch and the test command, and asks for findings that each name a file and a command that reproduces them. Drop findings that do not reproduce.
5. **Fix.** Send confirmed findings back to the worker's branch as a new `kr run --base agent/<name>`. Allow at most 3 rounds, and stop if the same failure repeats.
6. **Integrate.** Merge the branches into an `integration/*` branch yourself, run the full tests with `kr exec`, then open the PR.

Agents push only `agent/*` branches, and the steering in `kiro/steering/agent.md` asks them to check their own push with `git ls-remote` and to report failures instead of claiming success. Both are instructions to the model, not technical controls. Check `git ls-remote --heads fork 'agent/*'` yourself before you rely on a branch.

## Windows and macOS notes

- Progress lines go to stderr on macOS and Linux and to stdout on Windows, so Windows PowerShell 5.1 doesn't report `NativeCommandError`. Set `KR_PROGRESS=stdout` or `KR_PROGRESS=stderr` to choose. Errors always use stderr.
- `kr` switches its output to UTF-8, so Windows code pages don't break job output.
- `kr fetch` in Git Bash: Git Bash rewrites `/mnt/s3files/x` to `C:/Program Files/Git/mnt/s3files/x` before `kr` sees it. `kr` maps that Git path (also `C:\Program Files (x86)\Git\...`) back to `/mnt/s3files/x` without a warning. Any other drive-letter or UNC path (`D:\x`, `\\server\x`) fails with a hint to set `MSYS_NO_PATHCONV=1`, because the files are on the Linux runtime. Backslashes are changed to `/` only when the argument has a backslash and no `/` (`dir\file` becomes `dir/file`); a mixed or other path is sent as you typed it.
- Git bundles are binary, so line endings in your files reach the runtime unchanged. The repository's `.gitattributes` keeps `kiro/` files on LF when you clone on Windows with `core.autocrlf=true`.

## Browser testing

The image includes [Playwright CLI](https://github.com/microsoft/playwright-cli) and Chromium, so the agent can open a running app, click through flows and take screenshots. Google Chrome has no Linux arm64 build, so pass `--browser=chromium` to `playwright-cli open`. The steering file already tells the agent to.

## AWS access in the session

By default the runtime role has only what kr needs, so `aws` and `cdk` calls that reach AWS fail inside a session. `cdk synth` works offline; `cdk diff` does not. The credentials are the runtime role's, not your SSO login.

To let the agent look at your account, set the option when you onboard or upgrade:

```bash
kr onboard --aws-access view --profile <PROFILE> --region <REGION>
kr upgrade --aws-access view      # or --aws-access none to switch it off again
```

`kr upgrade` keeps the current setting when you leave the option out. The sessions that are already running pick up the change after `kr stop`.

- **`none` (default).** Use it when the work needs no AWS calls: builds, tests, `cdk synth`, code changes.
- **`view`.** Attaches the AWS managed policy `ViewOnlyAccess` (list and describe calls) and denies listing other developers' folders in the shared bucket. Use it when the agent must inspect existing resources, for example to find a VPC or a stack. It never allows creating, changing or deleting resources. It does not allow reading object contents, secrets, parameters or log events. Do not use it if the account holds resource names or configuration you do not want the agent, or anything it reads from the web, to see. See the [Security Guide](security-guide.md#aws-access-in-the-session).

## Cost guardrails

Off by default. To get email alerts about what your runtime costs, set a monthly amount and an address when you onboard or upgrade:

```bash
kr onboard --monthly-budget 100 --budget-email you@example.com
kr upgrade --monthly-budget 100 --budget-email you@example.com
kr upgrade --monthly-budget 0     # switch the guardrails off again
```

You need both options. `kr upgrade` keeps the current values when you leave them out, and takes one option alone if the other is already set. AWS sends a confirmation email to the address; accept it, or the alarm emails are not delivered.

- **Budget.** An AWS Budgets budget (USD per month) on resources tagged `Owner=<your name>`. It emails at 80% of the amount spent, at 100% spent and when the forecast passes 100%. The `Owner` cost allocation tag must be activated once in the Billing console (a lead does this), and AWS shows spend there after up to 24 hours.
- **Alarm.** A CloudWatch alarm on the runtime's memory use (`MemoryUsed-GBHours`). It emails when the runtime uses more than 192 GB-hours in 24 hours, which is one 8 GB session running all day.

Neither stops the runtime. Use `kr stop` to end a session.

## Project MCP servers, agents and hooks

`kr run` and `kr exec` start from your repository, so commit the Kiro configuration there:

- `.kiro/settings/mcp.json` for MCP servers.
- `.kiro/agents/<name>.json` for custom agents and their hooks.
- `.kiro/steering/` for steering (already covered by the [Modification Guide](modification-guide.md)).

Uncommitted files are included by `kr exec`, but `kr run` sees only what is pushed to GitHub.

## What works on AgentCore

Checked inside sessions with kiro-cli 3.8.1, through `kr exec` running `/app/run.sh chat` and through a tmux session like `kr attach`:

- **MCP servers** from the project's `.kiro/settings/mcp.json`. A stdio server started with `npx` (`@modelcontextprotocol/server-everything`, its echo tool) and one started with `uvx` (`awslabs.aws-documentation-mcp-server`, `search_documentation`) both worked. MCP servers need outbound internet. Neither of these needed AWS credentials.
- **Hooks** in a custom agent: `agentSpawn`, `userPromptSubmit`, `preToolUse`, `postToolUse` and `stop` all fired. On first use kiro-cli upgrades the agent file to its V3 format and keeps a `.bak` copy.
- **Subagents.** The `general-task-execution` sub-agent works under the guard (kr installs an agent of that name with the same hook). Other built-in sub-agents are not guaranteed to be available under `--agent kr-guard`.
- **Reading image files** from disk, for example a PNG in the workspace.
- **Slash commands** in the interactive session: `/help`, `/tools`, `/model` (lists models), `/context` and `/spec` (reports "No specs found under .kiro/specs/" when there are none).
- **Build tools**: `cdk init app --language typescript` and `cdk synth` succeed offline, `uv init --python 3.12 && uv run` uses the preinstalled Python 3.12, and a native npm module (bcrypt) builds. The full tool list is in the [Architecture Deep Dive](architecture-deep-dive.md).

Not verified: pasting images from your laptop clipboard into `kr attach` (`/paste` reads the microVM's clipboard, not your laptop's), mouse support, Kiro Powers, and `kiro-cli --cloud`.

Not in the image, on purpose: Docker and Podman (they cannot run in the microVM; build container images in CodeBuild), Java, Go and Rust (the UBC CIC stack is TypeScript, Node and Python), `gh` (the agent opens no PRs; it prints a compare link) and `sudo`.

## Limitations

| Limit | What it means |
| --- | --- |
| No Docker | Container images cannot be built or run in a session. Build them in CodeBuild. |
| arm64 only | The machine is aarch64 (Amazon Linux 2023). Tools without an arm64 build do not run. |
| No root | The agent runs as user `agent` (uid 1000) with no `sudo`. |
| Local disk is temporary | Nothing on the session's local disk survives the session. Only `/mnt/s3files` does. `kr resume` still works after the session ended: the conversation is saved to shared storage and the workspace is rebuilt from the safety branch. See [What survives when a job ends](#what-survives-when-a-job-ends). |
| No inbound ports | Nothing can connect in. Use Playwright screenshots and `kr fetch` to see results. |
| No private networks | The runtime cannot reach a VPN, a private network or services running on your laptop. |
| Open outbound internet | Traffic leaves through the shared NAT gateway to any destination. |
| Kiro API key | Kiro signs in with a Kiro API key, which needs a plan that allows API keys. |
| GitHub vs local files | `kr run` works on GitHub and sees only pushed code. `kr exec` sends your local changes. |
| Push check | After a `kr run` or `kr resume` job that would otherwise exit 0, `kr` checks every local branch and a detached HEAD for new commits. An `agent/*` branch must be on your fork under the same name and commit, and any other branch must be contained in some fork ref. If not, the log says so and the job exits with code 5, even if the agent claimed a push. A job that already failed keeps its own exit code. Jobs without new commits are not affected. Unpushed commits and uncommitted changes are also saved to a safety branch (see [What survives when a job ends](#what-survives-when-a-job-ends)). |
| Time limits | A job stops after 7 h 30 min by default (stack parameter `JobTimeoutSeconds`, at most 8 hours). A session lasts at most 8 hours and ends after 1 hour idle by default (`kr onboard --idle-timeout`). |
| AWS access | `none` by default; `view` is read-only. See [AWS access in the session](#aws-access-in-the-session). |
