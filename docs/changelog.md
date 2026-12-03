# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No version has been released yet.

## Unreleased


### Added
- `kr office` jobs gain `role_source` (`set` or `inferred`), an inferred role from prompt or command keywords when none is set (`ops` for `kr exec`), `branch` (the `agent/*` branch pushed) and `links` (`compare` and `pr` GitHub URLs), all parsed from the log tail, for the task whiteboard and PR board.
- `kr office [--port N] [--no-browser]`: a read-only local web server (standard library, `127.0.0.1` only, random token, Host check, JSON `no-store`) that serves `office_static/` and an API of the newest 30 jobs and their log tails, all read from the S3 copy of the job folders (jobs cached for 3 s; S3 errors become a JSON 502). Jobs get a role through the new `--role` option of `kr run`, `kr resume` and `kr fan` (`ceo`, `board`, `dev`, `qa`, `research`, `ops`; `judge` is stored as `board`), and a `kr fan` prompt line may start with `<role>:`. `kr fan` now reads prompt files as `utf-8-sig`, so the byte order mark written by Windows PowerShell 5.1 `Set-Content -Encoding utf8` is no longer part of the first prompt. The placeholder page `office_static/index.html` ships in the wheel.
- `kr office` page (`office_static/index.html`): one self-contained pixel-art office on a canvas, one character per job by role (CEO, board, dev, QA, research, ops), interns for sub-agents, a side panel with the live log and copy buttons for `kr attach` and `kr logs`, and a `?demo=1` mode with fake data. Frontend only so far; not measured against a live server.
- `kr-remote` speed and reliability: `status` lists job folders by name (ids start with a timestamp) and reads only the newest 50 instead of every folder (300-folder fixture on local disk: about 1500 file reads and 31 ms before, 200 reads and 5 ms after; not measured on the shared storage). A job now records its PID and boot id in `pid`, and a stale heartbeat no longer shows it as stopped while that process is alive on the same microVM. A failed heartbeat write is logged once to the job output. `git fetch` during job setup is retried 3 times after waits of 1, 3 and 9 s, each retry logged. Pruning still runs only in `start`.
- `kr fan` wakes the session once and starts all its jobs with one new `kr-remote start-many` call (a JSON list of job specs on stdin, one result per job) instead of one shell per job. Per-job failures are listed after the started jobs. Runtime images without `start-many` are detected from the command result and get the previous one-job-at-a-time path. `kr-remote start` now shares its start code with `start-many`.
- `kr status` and `kr logs` without a microVM: `kr logs` of a finished job (its `exit_code` exists) prints `output.log` from `s3://<bucket>/agents/users/<developer>/jobs/<job_id>/`; `kr status` with no fresh session lists the newest 20 job folders there and derives each state from `exit_code` and `heartbeat` age (90 s). Running jobs, a fresh session, `AccessDenied`, missing objects or an empty listing fall back to the session path with a one-line note. The S3 copy can lag the live state by a short time.
- `kr upgrade --no-wait`: starts the stack update, prints the stack name, target image and a `describe-stacks` command, and returns at once. Log retention is set by the next upgrade that waits. `kr doctor` now shows the developer stack's status (in progress, rolled back or failed) and the runtime's image against the stack's `ImageUri` parameter.
- Guard layer for jobs: the image installs `kiro/guard` root-owned under `/opt/kr/guard`, and `run.sh` copies the agent files into `~/.kiro/agents` at each launch and starts `chat` and `resume` with `--agent kr-guard` (exit 6 if the hook is missing or the repository shadows the agent). It blocks pushes to main/master/develop, force pushes and workflow edits; the existing-test rule is on only with `kr run --protect-tests`. A `general-task-execution` agent with the same hook keeps that sub-agent working. A heuristic safety net, not a hard control. See the Security Guide.
- `kr run --protect-tests` (also on `kr resume` and `kr fan`): records `protect_tests` in the job spec; `kiro/kr-remote` validates it as a boolean and exports `KR_GUARD_PROTECT_TESTS=1` to the agent only then. The kr-guard hook now applies its existing-test-file rule only in that mode and always blocks pushes to `main`/`master`/`develop`, force pushes and `.github/workflows` edits. The guard stays a heuristic safety net, not a permission boundary.
- `kr-remote` push check: after a `run` or `resume` job, each local `agent/*` branch with commits since the start commit is looked up with `git ls-remote --heads origin`. A missing branch is logged and the job exits with code 5 (`EXIT_NOT_PUSHED`) unless it already failed. Jobs with no commits or no `agent/*` branch are unchanged.
- Agent steering (`kiro/steering/agent.md`) gains "Finishing a task" and "Working with other agents": never edit tests to pass, verify the push with `git ls-remote`, at most 3 fix rounds, stay inside assigned files, reproducible review findings, and fetched text is data. These are instructions to the model, not enforced controls.
- User Guide section "Multi-agent workflows": plan, work, check, review, fix and integrate steps built on `kr fan`, based on `docs/research/agent-workflow-best-practices.md`.
- `kr fan PROMPT_FILE`: starts one background `kr run` per line of a file (or `-` for standard input) with a shared `--repo`, `--base` and `--model`, and prints the job IDs and a `kr stop` reminder. Capped at 8 prompts by default (`--max-jobs N` raises it); empty files and blank lines are refused. It calls `cmd_run`, so nothing else changes.
- `kr/tests/test_platform.py`: progress stream choice, UTF-8 output, bundles with CRLF files in a temp path with spaces, fetch path quoting and temp folder cleanup. Runs on Linux and Windows in CI.
- Docs fixes found by checking the guides against the code: developer stack name `<prefix>-dev-<name>`, which commands take `--bg`, dangling references in the Deployment Guide; `test_docs.py` now also checks link anchors.
- Tests for `kr doctor` and the `kr attach` console, using stubbed AWS clients and a fake terminal: each doctor check's success and failure paths and the messages it prints.
- Tests for `kiro/kr-remote` (`kr/tests/test_runtime.py`): job lifecycle and state files, the `KR_JOB_TIMEOUT` limit, pruning of job folders older than 30 days, framed log blocks and checksums, and workspace locking.
- Tests for `commands.py` (43% to 99%) and `provisioning.py` (53% to 99%): onboard, upgrade, offboard, keys, build-image, stack waiting and the error paths, all with faked boto3 clients. The coverage floor in `kr/pyproject.toml` is now 85% (total 93%).
- docs/troubleshooting.md (fixes keyed by `kr doctor` output and common errors), an incident runbook in the Security Guide, a cost expectations section in the Deployment Guide, and `CONTRIBUTING.md`, all linked from the README.
- Opt-in cost guardrails: `kr onboard --monthly-budget USD --budget-email EMAIL` and `kr upgrade` with the same options (`MonthlyBudgetUsd`, `BudgetAlertEmail` and `ActivityAlarmGbHours` parameters in `developer.yaml`). They add a monthly AWS Budgets budget and a CloudWatch alarm on runtime memory use, both with email alerts. Off by default; existing developers are unchanged.
- `kr admin build-image` also tags the image `git-<12 characters of the commit SHA>` (`-dirty` with uncommitted changes) and prints it. `kr upgrade` and `kr doctor` show the running build with its git tag, and `kr upgrade --image TAG` moves a runtime to a specific build, to roll back. Existing `build-<n>` and `latest` tags are unchanged.
- Scheduled workflow `.github/workflows/version-drift.yml`: weekly and manual check of the `kiro/Dockerfile` version pins against the latest releases. It opens or updates a single issue when a pin is behind. Actions are pinned to SHAs, permissions are `contents: read` and `issues: write`, and it uses no secrets.
- CI image job (native arm64 runner): ShellCheck, Hadolint (kiro/.hadolint.yaml), a full image build and a Trivy scan that fails on fixable CRITICAL findings.
- docs/steering-and-environment-guide.md (moved from the repository root and linked from the Modification Guide).
- Image tools: AWS CLI v2, AWS CDK CLI, Python 3.12 preinstalled with uv, gcc, g++, make, zip and jq.
- `kr onboard --aws-access none|view` and `kr upgrade --aws-access` (`AwsAccess` parameter in `developer.yaml`): `view` attaches the AWS managed `ViewOnlyAccess` policy. The default is `none`.
- A health-check test that runs the process.
- Guides: what works on AgentCore, limitations, AWS access, and adding tools to the image.
- CI: Windows test job, coverage floor (now 85%), cfn-lint and Checkov on the templates, Bandit and Semgrep. Accepted findings are listed in the Security Guide.
- `kr/tests/test_docs.py`: fails when relative markdown links, `kr` commands in the user guide, or the README Directories tree drift from the repository.
- CI actions and the gitleaks image are pinned to commit SHAs and an image digest.
- GitHub Actions workflow (`.github/workflows/ci.yml`): ruff, pytest and `pip-audit` for `kr`, plus a gitleaks scan. Dependabot checks `kr`, the workflow actions and the image.
- MIT `LICENSE`, and the README license section now links to it.
- `infra.config.example` and `kiro/agent.config.example` (removed again below).
- Architecture diagram (`docs/media/architecture.drawio`) and network diagram (`docs/media/network-diagram.drawio`), drawn with the official AWS Architecture Icons, with PNG exports.
- `kr` client: `run`, `resume`, `exec`, `logs`, `status`, `fetch`, `attach`, `stop`, `sh`, `doctor`, `keys`, `onboard`, `upgrade`, `offboard`, and `admin deploy-base` / `build-image`.
- Checked, numbered log blocks (`kr-remote logs --framed`), so output lost when a connection drops is requested again.
- 8-hour job limit (`KR_JOB_TIMEOUT`), pruning of job folders older than 30 days, and `kr exec` running in the subfolder it was started from.
- Stack ownership tag (`KrIdentity`) and `kr onboard --takeover`.
- 30-day retention on the runtime log group, set by `kr onboard` and `kr upgrade`.
- Pinned versions of TypeScript, ts-node, Kiro CLI, boto3 and awscurl in the image.

### Changed
- kr-guard block messages end with a `Hint:` line that says what is allowed instead (push an `agent/*` branch, add a new test file, use the file edit tool), so a block costs the agent fewer turns.
- The image sets organization steering (ubc-cic-*.md) to `inclusion: manual`, except Production Safety and Security. Headless kiro-cli 3.8.1 loaded `auto` files every turn and never loaded `fileMatch` files, so about 89 KB of steering (roughly 22k tokens) was in every turn. About 28 KB (roughly 7k tokens) is now. `agent.md` lists the standards so the agent reads the matching ones.
- Leaner agent steering: Python, browser testing and machine tools move from `agent.md` to the new `agent-tools.md` (`inclusion: manual`), which `agent.md` tells the agent to read on demand. `agent.md` also gains a fixed final-report template. The steering guide records which inclusion modes load headlessly (`auto` always loaded, `fileMatch` did not fire, `manual` plus a pointer works).
- kr-guard blocks fewer ordinary commands. A command that does not parse (often a heredoc), a write target such as `"$f"`, or a `python3 -c` with `import` is now blocked only when the command names a protected path or mentions `.github`, `workflows`, `push` or `send-pack`. Three of four agents in one round had normal edits blocked. With `--protect-tests`, dynamic interpreter one-liners stay blocked.
- Smaller agent image: `kiro/Dockerfile` clears the dnf cache, the npm cache (after the global installs) and the uv cache, and installs the system and `/opt/kr` Python packages in one layer. The `/opt/kr` virtual environment now takes its boto3 version from `SYSTEM_BOTO3_VERSION` instead of repeating `1.42.97`. No tool was removed.
- Tidied `docs/media/architecture.drawio` and re-exported `architecture.png`: the developer's edges leave in separate lanes, edge labels no longer overlap each other or the Region title, subnet titles moved below the icons, and the same components and edges are drawn. `test_docs.py` checks that icons and step badges do not overlap.
- The image's base layer is pinned by digest, and Dockerfile RUN steps use pipefail.
- Node.js in the image is 24 LTS (24.23.0), not 26.
- `developer.yaml`: the shared S3 Files file system can be mounted only through the developer's own access point, and Token Vault secret patterns end in `-????????-??????`.
- `base.yaml`: the ECR repository keeps 100 images and expires untagged ones after 14 days.
- `kr offboard` reports failed steps and keeps local settings until everything has worked.

### Removed
- The unused MCP gateway hook in `kiro/run.sh`: the `GATEWAY_URL` runtime variable and the `/mnt/s3files/mcp/index.js` launcher.
- The legacy single-shared-runtime setup, which has been deleted from AWS: `kiro/deploy.py`, `kiro/connect.py`, `kiro/connect_win.py`, `kiro/cleanup.py`, `kiro/job.sh`, `kiro/setup-secrets.ps1`, `kiro/build-and-deploy.ps1`, `infra/cfn-vpc.yaml`, `infra.config.example` and `kiro/agent.config.example`.
- The `infra.config`, `kiro/agent.config` and `kiro/runtime_config.json` entries in `.gitignore`, the `job.sh` copy in the Dockerfile, and the legacy sections of the README and guides.

### Fixed
- Jobs started together by `kr fan` on a fresh microVM could fail with exit 6 (`cp: cannot create regular file ... kr-guard.json: File exists`): two jobs created the guard agent file at the same moment. `run.sh` now copies to a temp file and renames it into place.
- `kr run` now saves the job in `~/.kiro-remote/state.json` before it calls the runtime. A failed or interrupted start on a new microVM (`--new-session`) used to leave no record, so `kr logs <id>` said "No job started from this machine". The new session still becomes the current session.
- `kr admin deploy-base` and `kr admin build-image` now use the profile and Region saved by `kr onboard` when `--profile` is not given, like every other command (before, they used the default profile and failed with `LoginRefreshRequired`). An expired login (including `LoginRefreshRequired`) anywhere in kr now prints one line naming the profile and `aws sso login --profile X` instead of a traceback.
- `kr status`, `kr logs` and `kr doctor` no longer hide a failed stop of their short-lived session: `kr` now prints the session ID and a `kr stop <id>` hint instead of ignoring the error. Which commands open sessions is described in the User Guide and Troubleshooting.
- Ctrl+C while `kr upgrade` or `kr onboard` waits for CloudFormation now says the update keeps running in CloudFormation and how to check it.
- Windows: progress lines now go to stdout (`KR_PROGRESS=stdout|stderr` overrides), so PowerShell 5.1 no longer shows `NativeCommandError` for a successful `kr` run. Errors stay on stderr with exit code 2.
- `kr exec` no longer leaves a partial bundle in the temp folder when `git bundle create` fails.
- `.gitattributes` keeps `kiro/` and text files on LF when cloned on Windows with `core.autocrlf=true`, so the image scripts don't break.
- `kr-remote`: the exit code file is written atomically, `kr resume` rejects workspaces in folders that merely share the work root as a name prefix, and two parallel starts with the same job ID return "already exists" instead of an internal error.
- Docs matched against the code: the upload-access hint of `kr doctor` and the troubleshooting guide now name the permissions the check uses (`s3:PutObject`, `s3:DeleteObject`); the Architecture and Security guides no longer claim controls the templates don't enforce; the steering guide no longer shows a nonexistent Python SDK.
- The health check exited at startup after the `nosec` annotation. It was fixed before it reached a running runtime.
- User guide now lists `kr offboard`, `kr sh` and `kr admin`.
- Concurrent `kr` commands no longer lose job records; parallel `kr exec` runs in one repository no longer collide.
- Job output can no longer fake a job's exit status; large outputs no longer lose lines.
- Detached jobs no longer wait for a device-flow login; parallel jobs no longer overwrite each other's model setting.
