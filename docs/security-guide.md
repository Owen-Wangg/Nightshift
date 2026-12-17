# ns Security Guide

What the ns CloudFormation templates and client enforce, and what they leave to you.
Templates: `kr/src/nightshift/templates/base.yaml` (shared, deployed by
`ns admin deploy-base`) and `developer.yaml` (one per developer, deployed by `ns onboard`).

## Network

![Network Diagram](./media/network-diagram.png)

> Editable source: [`media/network-diagram.drawio`](media/network-diagram.drawio)
## Implemented

**Network (`base.yaml`)**
- Runtimes run in private subnets in two Availability Zones. They have outbound access only,
  through one shared NAT gateway. The security group allows NFS (2049) only from inside the VPC.
- VPC flow logs record rejected traffic, kept for `LogRetentionDays` (default 30).

**Storage (`base.yaml`)**
- The shared bucket is versioned, encrypted with SSE-S3, blocks public access, denies non-TLS
  requests and is retained when the stack is deleted. `exchange/` objects expire after 7 days and everything under `agents/users/` after 35 days.
  Replaced versions of those objects expire after 2 days (1 day for `exchange/` and `build/`); other
  objects keep old versions for 30 days.

**Per-developer isolation (`developer.yaml`)**
- Each developer has their own runtime, IAM role, Token Vault keys and storage folder.
- The shared S3 Files file system can be mounted only through the developer's own access point
  (`s3files:AccessPointArn` condition on `ClientMount`, `ClientWrite` and `ClientRootAccess`).
  Without it, any role that can mount the file system could read another developer's folder.
- The role can read only its own Token Vault secrets. The secret ARN patterns end in `-????????-??????`
  (Token Vault names secrets `<provider>-<8 characters>-<6 characters>`), so developer `bob` cannot match the
  secrets of developer `bob-kiro`, whose names are longer.
- S3 access is limited to `agents/users/<name>/` and `exchange/<name>/`.
- The runtime role cannot deploy or change AWS resources.

**Setup (`ns onboard`, `ns offboard`)**
- `ns onboard` records the creating login in the `KrIdentity` stack tag and refuses to overwrite a
  stack that another login created. This check runs before any key is stored.
- Keys go from a hidden prompt straight to Token Vault. The GitHub token is checked against the
  GitHub API first. ns never writes keys to disk.
- `ns offboard` reports failed steps, continues with the others, and keeps your local settings
  until everything has worked.

**Jobs**
- Jobs stop after 7 h 30 min by default (`JobTimeoutSeconds`, at most 8 hours). A detached Kiro job whose Kiro key can't be fetched fails with exit code 3 instead
  of waiting for a device-flow login that nobody can answer.
- The git credential helper answers only for the repositories of the jobs on the microVM. git sends the repository path to the helper (`credential.useHttpPath`), and the helper compares it with `/run/kr-job/repos`, a list of the `origin` and `upstream` repositories of each job workspace. `run.sh` adds a job's repositories before the agent starts, `kr-remote` adds them before its first git call, and the file only grows: it is one list per microVM, shared by all jobs on it. Other repositories get no token. The helper retries Token Vault lookups that fail on a connection or throttling error.
- A Claude job has a spend cap (`--max-usd`, else `JobMaxUsd`, default 20 USD, estimated from tokens) and at most 200 turns. A zero, empty-as-unlimited or non-numeric cap is refused.
- The markers that frame a command's output in the runtime shell carry a random per-run token. Job logs are read as checksummed blocks, and the `__KR_EXIT__` line is a job's exit status only when it ends the stream, so job output cannot fake an exit status.

**Image**
- ECR scans on push. Node.js, AWS CDK, TypeScript, ts-node, uv, Kiro CLI, Claude Code, boto3 and awscurl are pinned in
  `kiro/Dockerfile`. Node.js, uv and Claude Code are checked against pinned SHA-256 values. The Kiro CLI installer only checks a hash it reads from the same host, which guards against a damaged download, not a compromised vendor (see "Image downloads").

## ns office (local web page)

`ns office` starts an HTTP server on `127.0.0.1` for as long as the command runs. It is read-only: it reads the S3 copy of one developer's job folders with that developer's own AWS credentials and the local `state.json`, and starts or changes nothing.

- The browser stores only small settings: keys that start with `kr-office-pref-` and one on/off flag for notifications (`krOfficeNotify`). No token and no job data is stored in `localStorage` or `sessionStorage`.
- **What the token grants.** Anyone who holds the token can read the newest jobs (30 by default, at most 100) of that developer: prompts (up to 4000 characters), log tails and session ids. Logs are shown as written, not redacted.
- **Checks on each request.** The `Host` header must be `127.0.0.1:PORT` or `localhost:PORT`. Requests with `Sec-Fetch-Site` of `cross-site` or `same-site` get 403. `/api/*` needs the token in the `X-Kr-Token` header. `/` takes the token in the query, a one-time `/open/<ticket>` (when `KR_OFFICE_HIDE_TOKEN=1`) or the cookie. No CORS headers are sent. `/static/` needs no token and serves only the page's own known file types.
- **Page content.** Scripts run only with a per-response nonce; the page writes job text with `textContent`. Bidirectional, zero-width and control characters in job text are shown as escapes. Styles run only with the same per-response nonce (no inline styles), and `/static/index.html` returns 404 (the page is served only at `/`).
- **Limits.** At most 32 requests run at once and 16 connections queue. The request line and headers must arrive within 10 seconds. A job's links are used only when they point at its repository or fork and have no `.`/`..` path segment.

Known limits, not fixed:

- The default URL (printed and passed to the browser) holds the token, so it can show in the process list, the browser history and terminal scrollback. This is a known limit and the default is unchanged. Setting `KR_OFFICE_HIDE_TOKEN=1` makes `ns office` print and open a one-time `/open/<ticket>` URL instead, but the long-lived token still works in `?token=`.
- The cookie holds the API token, has no expiry, and browsers send cookies to every port on `127.0.0.1`. A local program with the cookie can read the page and the API.
- The repository allow-list, state and branch come from `spec.json`, `result.json` and the log in the job folder, which the job itself (or an injected agent) can write. The Open button can be moved to another repository on github.com, and "blocked" or error badges can be faked by log lines. Mitigation, only when `ns office` runs inside a git repository with GitHub remotes: the page gets those remotes' owner/repo names from `/api/session` (`trusted_repos`) and shows a link to any other repository as plain text `unverified link to owner/repo`, without an anchor. Otherwise (outside a repository, or an older client) the button names its target (`Open owner/repo pr`) and its tooltip holds the full URL, so a moved link is visible but not blocked. State, branch and badges are not validated.

## Guard layer for jobs

`ns run` and `ns resume` start the agent as `kiro-cli chat --agent kr-guard` (Kiro engine) or as Claude Code (`claude -p --permission-mode bypassPermissions`) with the same hook registered in its managed settings (see [Claude engine](#claude-engine-data-residency-iam-and-guard)). The `kr-guard` agent has one `preToolUse` hook (`/opt/kr/guard/hooks/run-guard.sh`) that checks every tool call and blocks: `git push` to `main`, `master` or `develop` (also inside subshells, groups, `if`/`while`, `$( )`, backticks, `bash -lc`, wrappers such as `timeout`, `env -i` and `nohup`, and scripts it runs), force pushes, git config that hides or redirects a push (`alias.*`, `include.*`, `remote.*.push`, `push.*`, `core.hooksPath`, `branch.*.merge`, the `GIT_CONFIG_*` variables), edits to `.github/workflows`, writes to Nightshift's own files (`~/.kiro` except runtime state, `/app`, `/opt/kr`, `~/.gitconfig`, `/etc/gitconfig`) and to a repository's `.kiro/settings`, `.kiro/hooks`, `.kiro/steering` and `.kiro/agents`, and calls to the git credential helper (`git credential`, `git-credential-tokenvault`), `aws secretsmanager` and `aws bedrock-agentcore`. The full table is in `kiro/guard/README.md`. One more rule, no edits to existing test files, is off by default and on only for jobs started with `ns run --protect-tests`, because many tasks legitimately extend existing tests.

How it is set up (`kiro/Dockerfile`, `kiro/run.sh`, `kiro/guard/`):
- The guard files are copied to `/opt/kr/guard` in the image, owned by root and not writable by the `agent` user, so a job cannot edit the hook. The launcher files in `/app` are root-owned too (0755, `healthcheck.py` 0644), and the build fails if anything under `/app` or `/opt/kr` is group- or world-writable or owned by `agent`.
- `run.sh` copies the agent JSON files into `~/.kiro/agents` at every launch (mode 0444), so a tampered copy does not survive to the next job.
- `--agent kr-guard` is explicit. If the agent is missing, `kiro-cli` exits 4 instead of running unguarded.
- `run.sh` exits 6 if the hook script is missing or not executable (`kiro-cli` would otherwise treat a missing hook as "allow").
- Before `chat` and `resume` jobs, `run.sh` moves the repository's `.kiro/settings` (MCP servers), `.kiro/hooks` and `.kiro/agents` to `~/.kr-quarantine/` and logs one line; `.kiro/steering` is kept. A symbolic link as `.kiro` exits 6.
- An agent named `general-task-execution` with the same hook is installed too, because the built-in one is not found under `--agent kr-guard`. Tested: with it, a sub-agent write to a protected file was blocked by the hook; without it, `invoke_sub_agent` returned "not found in registry".

**Limits.** The guard is defense in depth, not a hard control. It is a heuristic parser of tool calls and shell text, and a determined agent (or a prompt-injected one) can get around it: a script in a language the guard does not read, obfuscated shell, `git checkout .` and other bulk operations, a push through a different tool or the GitHub API, or an `--agent`-less `kiro-cli` started from `ns attach`. The guard does not apply to interactive sessions. The controls that hold are file permissions and server-side branch protection on the fork and upstream. The image copies `/app` (the launcher, `kr-remote`, the credential helper, the health check) and `/opt/kr` (the guard and Nightshift's Python environment) as root with modes 0755/0644, and the Docker build fails if anything under them is writable by group or others or owned by `agent`. `~/.kiro/agents` belongs to the agent user, so the guard's block on writes there (and the 0444 mode `run.sh` gives the installed files) is only a heuristic: `run.sh` copies the files again at the next launch. Turn on branch protection for `main`, `master` and `develop`, and scope GitHub tokens to the forks the agent pushes to. Details and test results: `kiro/guard/README.md` and `docs/research/guard-redteam.md`.

### End-of-job protected-path audit (detect only)

When a job ends, `kr-remote` compares the workspace with the commit the job started from and writes the result to `result.json` under `protected`: `{"checked", "paths": [{"path", "kind", "how", "status"}], "total", "truncated"}`. It lists changes to `.github/workflows/`, agent-config files (`CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `AGENTS.override.md`, `.mcp.json`, matched without regard to case) and, only for `--protect-tests` jobs, test files. `how` says where the change was found: `committed`, `uncommitted` (tracked, staged or not), `untracked`, `other branch` (a local branch compared from its merge base with the start commit), or `not saved: <reason>` (a file the safety snapshot kept off the branch). Paths over 100 are counted in `total` and cut from the list (`truncated`). Each path also gets a `warning: protected path changed` line in the job log (the first 20), and `ns logs` prints one line when `total` is above 0.

What it is not:
- **It does not block or undo anything.** The job has already run and its work is already on the branch. A job that was asked to change CI is listed too. Treat it as a review prompt for the human who merges, not as a control.
- **`checked: false` means git failed**, so an empty list then proves nothing.
- **It reads the end state.** A change that was made and reverted, a branch that was created and deleted, a change to an ignored file, and any change in a nested git repository are not seen. Jobs without a git workspace (`ns exec`) get no `protected` key.
- The name lists copy the guard's constants. `kr/tests/test_vm_protected_audit.py` fails when they drift, and has one test per route listed above (committed, uncommitted, staged, untracked, rename in and out, deletion, symlink, side branch, skipped file, git failure, truncation).
- The behaviour inside a real microVM has not been run for this feature; the tests use a throwaway git repository.

**Kiro key handling.** `run.sh` fetches the key from Token Vault into memory and does not export it. It starts `kiro-cli` through `env KIRO_API_KEY=... kiro-cli`, so only that process gets the variable. Claude jobs never fetch it. The `kiro-cli login` and `kiro-cli chat` help pages list no other way to give it a key (no file, stdin or descriptor option). The risk that stays is in "Residual risks the board accepted" below.

## Claude engine: data residency, IAM and guard

With the claude engine (the default, see [Choosing an engine](user-guide.md#choosing-an-engine)) the job runs Claude Code, which sends prompts, file contents and tool output to Amazon Bedrock. `run.sh` sets `CLAUDE_CODE_USE_BEDROCK=1` and `AWS_REGION` to `KR_BEDROCK_REGION`, so every call is made to Bedrock in that Region and signed with the runtime IAM role. The developer stack parameters `BedrockRegion` (default `ca-central-1`) and `BedrockProfilePrefix` (default `us`; `us`, `eu`, `apac` or `ca`) set `KR_BEDROCK_REGION` and `KR_BEDROCK_PROFILE_PREFIX`. The table shows the defaults. Where the model then processes the data depends on the inference profile:

| `--model` | Inference profile (default: called in `ca-central-1`) | Regions that can process the request |
| --- | --- | --- |
| `sonnet` (default) | `us.anthropic.claude-sonnet-5-5` | `ca-central-1`, `us-east-1`, `us-east-2`, `us-west-2` |
| `haiku` | `us.anthropic.claude-haiku-5-5` | `ca-central-1`, `us-east-1`, `us-east-2`, `us-west-2` |
| `opus` | `us.anthropic.claude-opus-5-5` | `ca-central-1`, `us-east-1`, `us-east-2`, `us-west-2` |

- All three models can process data in Canada or the United States (cross-Region inference within North America). The Canada-only `ca.` profiles for Sonnet and Haiku are not used, and the runtime role does not allow them. A call through a profile needs every destination Region of that profile to be allowed, so an account whose policy denies Bedrock in `ca-west-1` would fail every `ca.` call with `AccessDeniedException`. Stored data (job folders, logs, the S3 bucket) stays in `ca-central-1`.
- The Regions were checked on 2026-12-09 with `aws bedrock get-inference-profile`. AWS can change a profile's Regions, so re-check before relying on this table. The role does not list destination Regions: it allows `anthropic.claude-*` foundation models in any Region, but only for calls that came through one of the three pinned profiles, so a change of the profile's Regions needs no template change.
- `global.` profiles are denied by an explicit IAM Deny (`NoGlobalInferenceProfiles`), because they can route to any Region. Note that Claude Code also uses Haiku for small background requests (`run.sh` sets `ANTHROPIC_SMALL_FAST_MODEL` to the Haiku profile), so a Sonnet or Opus job also calls Haiku.
- For comparison, Kiro processes requests in US or EU geographies, according to the [Kiro data protection documentation](https://kiro.dev/docs/privacy-and-security/data-protection/). Kiro jobs do not use Bedrock in your account.

**What the runtime role allows** (`developer.yaml`, statements starting with `Claude`):
- `bedrock:InvokeModel` and `bedrock:InvokeModelWithResponseStream` on the three inference profile ARNs in `BedrockRegion` with `BedrockProfilePrefix`, and `bedrock:GetInferenceProfile` on the same three (used by `ns doctor`).
- The same two invoke actions on `foundation-model/anthropic.claude-*` in any Region, only when the call came through one of those three profiles (condition `bedrock:InferenceProfileArn`). A direct call to a model, or a call to any other model, is not allowed by these statements.
- No `aws-marketplace` actions: Anthropic model access is enabled once by an admin in the account, not by the role.
- Existing roles get these statements with `ns upgrade`.

**Telemetry.** The image's managed settings and `run.sh` both set `DISABLE_TELEMETRY=1`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1` and `DISABLE_ERROR_REPORTING=1`. The binary is Claude Code 2.1.341, installed at `/usr/local/bin/claude` with a pinned SHA-256. These are the vendor's documented switches; ns did not capture network traffic to confirm that nothing else leaves the VM.

**Guard hook.** `/etc/claude-code/managed-settings.json` is installed root-owned in the image. It registers `/opt/kr/guard/hooks/run-guard.sh` as a `PreToolUse` hook for every tool (matcher `*`) and sets `allowManagedHooksOnly`, so hooks from a repository or the user's own settings do not run. The hook is the same `guard.py` as for Kiro: it blocks pushes to `main`, `master` and `develop`, force pushes, edits to `.github/workflows`, and writes to Claude Code configuration (`.claude/`, `~/.claude.json`, `/etc/claude-code`, `.mcp.json`, `CLAUDE.md`), and it blocks a nested `claude` run that changes settings or permissions. `run.sh` exits if the managed settings file is missing. The same limits as for the Kiro guard apply: it is a heuristic. `run.sh` starts Claude with `--permission-mode bypassPermissions`, and the hook was verified live in that mode: in a Claude job started through ns, a `git push` to `main` was blocked by the hook.

**Repository configuration is ignored.** `run.sh` starts Claude Code with `--setting-sources user` and `--strict-mcp-config`, and the managed settings set `enableAllProjectMcpServers` to false. A repository's `.claude/` settings, hooks, agents and commands, and its `.mcp.json` servers, are not loaded, so a pushed repository cannot add hooks or tools to a job. Only the repository's `CLAUDE.md` (and `.claude/CLAUDE.md`, not through a symbolic link, first 20,000 bytes) is passed in, as project notes between markers, below the guard and git rules, which it never overrides. The Claude log filter redacts AWS access keys, GitHub tokens and the key values held in the environment.

## Residual risk: secrets reachable from inside the runtime

A prompt-injected or misbehaving agent has the same access to secrets as the job it runs in. The guard does not prevent this.

- **The GitHub token can be fetched by any process in the runtime.** `git` gets it from the credential helper `/app/git-credential-tokenvault`, registered system-wide, and the helper calls Token Vault with the runtime role each time. The guard blocks the obvious `git credential fill` call and the helper binary, but it is a heuristic that does not cover every way to make git or curl print request headers (for example git's trace variables), so a process can still see the token as it passes through git, and the runtime role's own permissions (next bullet) let any process get the token another way, for example by calling Token Vault with the role's credentials. The helper never writes the token to disk, but that does not keep a process from asking for it. The helper itself answers only for the repositories of the jobs on the microVM (see "Jobs"), so `git` run against another repository gets no token from it; that is a scope limit for git, not a barrier against the role's own access.
- **The runtime role can read both secrets.** The `developer.yaml` role allows `bedrock-agentcore:GetResourceApiKey` on the developer's `-kiro` and `-github` providers and `secretsmanager:GetSecretValue` on the two Token Vault secrets behind them (statements `OwnIdentity` and `OwnTokenVaultSecrets`). The agent's AWS credentials are enough to read both values directly, without the helper or `KIRO_API_KEY`, whatever `--aws-access` is set to. The scoping keeps other developers' secrets out of reach, not the agent's own.
- **Outbound traffic is open** (see "Recommended, not configured by ns"), so nothing blocks a leaked value from leaving.

### Residual risks the board accepted

The board reviewed these and decided to accept them for now. They are limits of the design, not bugs waiting for a fix. Do not rely on a control that is not listed here.

1. **`KIRO_API_KEY` is reachable by the tool processes of Kiro jobs.** `run.sh` hands the key only to the `kiro-cli` process, and Claude jobs never get it. But `kiro-cli` 3.8.1 reads the key from an environment variable, and the shell commands the agent runs through `kiro-cli` can inherit it (`env`, `printenv`, `/proc/<pid>/environ` of the same user would show it). Whether `kiro-cli` removes it from its tool subprocesses was not tested (it needs a real key). A prompt-injected Kiro agent could print or send the key. The guard blocks the common ways to dump it, but it is a heuristic. What limits the damage: the key belongs to the developer, `ns keys` replaces it, it is never written to disk or git, and each job fetches a fresh copy. Rotate it after a Kiro job that handled untrusted input. Use the Claude engine for repositories you do not trust.
2. **One IAM role for everything in the microVM.** The agent, the tool processes it starts, `kr-remote`, `run.sh` and the credential helper all use the same runtime role. There is no separate identity for the runner and for the agent. So the agent can do whatever the role can: invoke the three Claude profiles, read the developer's two Token Vault secrets, and use the developer's own S3 folders, and with `--aws-access view` list and describe resources. Jobs of one developer share the microVM, so one job can read the files and the credential list of another. Isolation is between developers, not between a developer's jobs.
3. **The guard is heuristic defense in depth.** It parses tool calls and shell text and can be bypassed by a determined or prompt-injected agent (a script in a language it does not read, obfuscated shell, another tool, the GitHub API). It is a safety net. The controls that hold are file permissions, a fine-grained GitHub token limited to the forks, and server-side branch protection.

What limits the damage:

- Use a fine-grained GitHub token limited to the forks the agent pushes to, with only the permissions it needs, and a short expiry (for example 30 days). `ns doctor` warns 14 days before expiry. A token that only reaches the fork cannot touch the upstream repository.
- Keep branch protection on `main`, `master` and `develop` of the fork, so a leaked token cannot rewrite them.
- Rotate with `ns keys` (and revoke the old values at GitHub and where the Kiro key was issued) after any job that handled untrusted input, such as a prompt or repository you did not write. See [Rotate Token Vault secrets](#rotate-token-vault-secrets).
- Run jobs on repositories and prompts you trust, and review the work before merging.

## AWS access in the session

The `AwsAccess` parameter of `developer.yaml` (`ns onboard --aws-access`, `ns upgrade --aws-access`) sets what the runtime role may do with AWS.

**Implemented (`kr/src/nightshift/templates/developer.yaml`)**
- `none` (default): the role has only what ns needs. `aws` and `cdk` calls that reach AWS fail (checked: `ec2 describe-vpcs` returns `UnauthorizedOperation`).
- `view`: the AWS managed policy `ViewOnlyAccess` is attached, and the inline policy `kr-aws-view-guard` denies `s3:ListBucket` on the shared bucket outside `agents/users/<name>/` and `exchange/<name>/`.
- Checked as allowed with `view`: `ec2 describe-vpcs`, `cloudformation list-stacks`, `s3 ls` (bucket names) and `s3 ls` of the developer's own folder.
- Checked as denied with `view`: listing another developer's folder or the bucket root, `secretsmanager get-secret-value`, `ssm get-parameter`, `logs filter-log-events`, `s3 cp` to another prefix, `ec2 create-security-group`, `iam create-role` and `cloudformation delete-stack`.
- The credentials are the runtime role's, not the developer's SSO login.

**Recommended**
- Keep `none` unless the work needs it.
- `view` exposes resource names and configuration across the whole account, to the agent and to anything it reads. Use it only in accounts where that is acceptable.

## Incident runbook

For a lead with AWS admin access to the account. Names come from the code: developer `<name>` has the stack `<prefix>-dev-<name>`, the Token Vault API key providers `<prefix>-<name>-kiro` and `<prefix>-<name>-github`, and the workload identity `<prefix>-<name>`. The default prefix is `kr`. Add `--profile <PROFILE> --region <REGION>` to every `aws` command, and run `ns doctor` afterwards.

Order of work: cut access first (revoke at the source, then in AWS), then rotate, then investigate.

### Revoke a developer's keys

1. **Revoke at the source.** Deleting the Token Vault copy leaves the key valid elsewhere. Revoke the GitHub token on github.com (Settings, Developer settings) and the Kiro API key wherever it was issued.
2. **Remove the stored copies** so no session can fetch them:

   ```bash
   aws bedrock-agentcore-control delete-api-key-credential-provider --name <prefix>-<name>-github
   aws bedrock-agentcore-control delete-api-key-credential-provider --name <prefix>-<name>-kiro
   ```

   A detached job whose Kiro key cannot be fetched fails with exit code 3. The developer stores new keys later with `ns keys`.
3. **Cut their AWS login** (for example disable the user in IAM Identity Center). `ns` calls AWS with the developer's own login, so this stops them from starting jobs or reading output.
4. **End the running session** (see [Stop all runtimes](#stop-all-runtimes)). Branches already pushed to GitHub are not affected, so review them.

### Rotate Token Vault secrets

Each developer has two secrets, the two API key providers above. The base stack stores none.

- **The developer rotates:** create a new Kiro key and GitHub token, then run `ns keys`. It updates the providers in place. Revoke the old tokens at the source afterwards.
- **A lead rotates the GitHub token:** `aws bedrock-agentcore-control update-api-key-credential-provider --name <prefix>-<name>-github --api-key <NEW_TOKEN>`. Read the value from a hidden prompt or a secrets manager, not from shell history. Do the same with `-kiro` for the Kiro key.

Sessions fetch keys on demand, so the new value applies to the next fetch. Run `ns stop` to be certain. To rotate for everyone, repeat for every developer.

### Stop all runtimes

`ns stop` ends only the caller's current session. A lead has these options:

1. **Ask each developer to run `ns stop`.** Sessions also end after the idle timeout (default 3600 seconds, `ns onboard --idle-timeout`) and after at most 8 hours.
2. **End a session whose ID you know:** `aws bedrock-agentcore stop-runtime-session --agent-runtime-arn <RUNTIME_ARN> --runtime-session-id <SESSION_ID>`. Find runtimes with `aws bedrock-agentcore-control list-agent-runtimes`. This guide has no way to list every session ID, so you need it from the developer or the runtime logs.
3. **Delete the runtimes** by offboarding every developer (below). It is the supported route to remove a runtime.

Attaching a deny-all policy to each developer's runtime role (the `RoleArn` output of `<prefix>-dev-<name>`) should also block key and storage access, but this has not been tested here, and a stack update may remove it.

### Offboard a developer

1. If you distrust the machine or the keys, do [Revoke a developer's keys](#revoke-a-developers-keys) first.
2. The developer runs `ns offboard`. `--delete-files` also removes `agents/users/<name>/` and `exchange/<name>/` in the shared bucket. It deletes the stack, both providers and the workload identities, and keeps local settings if any step fails, so you can run it again.
3. If the developer is unavailable, a lead does the same by hand: `aws cloudformation delete-stack --stack-name <prefix>-dev-<name>`, the two `delete-api-key-credential-provider` calls above, and `aws bedrock-agentcore-control delete-workload-identity --name <prefix>-<name>` (and again for the runtime's ID). The bucket is versioned, so files stay until you delete their versions too.
4. Remove their AWS login and their GitHub access to your repositories.
5. Leftover resources are listed in [Cleanup and retained resources](deployment-guide.md#cleanup-and-retained-resources-ns).
## Cost guardrails

The `MonthlyBudgetUsd` and `BudgetAlertEmail` parameters of `developer.yaml` (`ns onboard --monthly-budget --budget-email`, `ns upgrade --monthly-budget --budget-email`) limit a developer's surprise spend.

**Implemented**
- Off in the template (`MonthlyBudgetUsd` 0, no email). Existing stacks get no new resources until a developer opts in; `ns onboard` asks new developers. Both values are needed; `ns` rejects one without the other.
- `CostBudget` (`AWS::Budgets::Budget`) filters on the `Owner` cost allocation tag, with email alerts at 80% actual, 100% actual and 100% forecast.
- `BedrockBudget`, created only when `BedrockBudgetUsd` is above 0 (`--bedrock-budget`; `--monthly-budget` does not create it), filtered on the service Amazon Bedrock for the whole account, because Bedrock spend through inference profiles carries no `Owner` tag. Alerts at 80% and 100% actual.
- `RuntimeActivityAlarm` (`AWS::CloudWatch::Alarm`) on `MemoryUsed-GBHours` of the developer's runtime over 24 hours (`ActivityAlarmGbHours`, default 128, at or above the threshold), published to the SNS topic `CostAlertTopic`, which has one email subscription (`BudgetAlertEmail`).
- `RuntimeActivityHourlyAlarm`, the same metric over one hour (`ActivityAlarmHourlyGbHours`, default 12; missing data is kept visible), so a runaway session is reported within about an hour. Both thresholds assume an 8 GB session; with a smaller `MemoryMiB` they fire later, so lower them. New stacks get these defaults; `ns upgrade` keeps an existing stack's values, except when `--monthly-budget` turns the guardrails on, which fits both thresholds to the stack's `MemoryMiB`.
- `ns onboard` asks for the amount (suggested 100 USD) and the email when none is set, and never resets an existing budget. With no terminal it asks nothing and `ns doctor` shows the missing budget.
- Per job, a Claude job is capped by `--max-usd` or `JobMaxUsd` (default 20 USD); this is estimated from tokens and approximate, so the budgets and alarms stay the backstop.
- Both only notify. Neither stops a runtime or changes permissions, and the runtime role gets no new access.

**Limits**
- The budget covers only resources tagged `Owner` (the developer's runtime and stack resources). The shared NAT gateway, ECR repository, bucket and S3 Files file system carry no `Owner` tag, so they are in no developer's budget. `ns doctor` warns when the tag is inactive.
- The budget sees no spend until the `Owner` tag is activated as a cost allocation tag; `ns admin deploy-base` activates `Owner` and `Project`. Kiro credits are billed and capped in the Kiro account, outside AWS, so no budget here sees them. There is no hard spend cap. Budget data lags by up to a day, so it is not a hard cap.
- The SNS topic has no customer KMS key: CloudWatch can't publish to a topic that uses the AWS managed key. It carries only the alarm name and the metric. The template skips Checkov `CKV_AWS_26` for it, with a comment.

## Recommended, not configured by ns

- **Runtime log group retention.** AgentCore creates `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`
  itself, so CloudFormation can't own it. `ns onboard` and `ns upgrade` set 30-day retention once the
  group exists, and `ns doctor` warns if it has none.
- **Outbound traffic is open** (any destination over the NAT gateway), because jobs need GitHub, package
  registries and Kiro. Add a network firewall or proxy if your policy requires an allow-list.
- **GitHub tokens** should be fine-grained, limited to the forks the agent pushes to, with an expiry.
  `ns doctor` warns 14 days before expiry.
- **Bucket encryption** uses SSE-S3. Use a customer-managed KMS key if your data classification needs one.

## Known gaps

These are not fixed yet:

- Beyond the credential helper's per-job repository list and what the token allows, nothing restricts which GitHub repositories a job can reach: the runtime role can read the token directly (see "Residual risk").

## An AWS account id is not a credential

Account ids and bucket names appear in some old commits and docs. An account id identifies an account; it grants nothing, and AWS does not treat it as a secret. It still tells a reader which account to probe, so a history that is published should not carry it. Agents never rewrite history. Before the repository is made public, the owner publishes from a history filtered with `git filter-repo --replace-text` (account id, bucket name, file-system and access-point ids) and an author mapping to a noreply address, then removes the `.gitleaksignore` fingerprints and reruns gitleaks. `.mailmap` alone does not hide the raw address in the commit objects.

## Accepted scanner findings

CI runs Checkov and cfn-lint on kr/src/nightshift/templates/ (see .github/workflows/ci.yml). These Checkov
findings on the base stack are skipped for now. They are recommendations, not configured:

| Check | Finding | What to do if your policy needs it |
| --- | --- | --- |
| CKV_AWS_18 | S3 server access logging is off on the shared bucket | Add a logging bucket and LoggingConfiguration |
| CKV_AWS_158 | Flow-log and build log groups use default encryption | Add a KMS key and KmsKeyId |
| CKV_AWS_136 | The ECR repository uses AES256, not a customer KMS key | Set EncryptionConfiguration to KMS |
| CKV_AWS_51 | `latest` and `git-*-dirty` ECR tags are mutable on purpose (`IMMUTABLE_WITH_EXCLUSION`); `build-<number>` tags are immutable | Drop the exclusions and use `IMMUTABLE` only after the build stops moving `latest` |

cfn-lint ignores E3006, E3002, W3037 and W3005, because its schema doesn't know the AgentCore runtime and
S3 Files resource types yet. Bandit and Semgrep findings that are false positives carry a # nosec comment with the reason.

### Advisories in the CI scanner tools

CI runs pip-audit on both lock files. `kr/uv.lock` (what users install) must be clean. `ci/uv.lock` holds
the scanner tools themselves, which run only on throwaway CI runners with read-only permissions and are
never shipped. These advisories in it are ignored, because the scanners pin the affected versions and a
full `uv lock --upgrade` does not clear them. Any other advisory fails the build.

| Package | Advisories | Why it can't be upgraded |
| --- | --- | --- |
| mcp 1.29.0 | CVE-2026-59951, CVE-2026-116684, CVE-2026-116685, CVE-2026-116686, CVE-2026-115563 | semgrep pins `mcp==1.29.0` |
| wcmatch 8.5.2 | CVE-2026-132276 | semgrep requires `wcmatch<9` |
| asteval 1.0.6 | PYSEC-2026-3807, GHSA-9w56-46f6-3qhx | checkov pins `asteval==1.0.6` |
| ecdsa 0.19.2 | PYSEC-2026-1325 | no fixed release |
| orjson 3.13.0 | PYSEC-2026-4403, PYSEC-2026-4404, PYSEC-2026-4405, PYSEC-2026-4406 | no fixed release (checkov, through cloudsplaining and policy-sentry) |

When Dependabot raises semgrep or checkov, re-run the audit and remove each `--ignore-vuln` in
.github/workflows/ci.yml that is no longer needed.

### Image downloads

The Node.js and uv tarballs are checked against SHA-256 values pinned in kiro/Dockerfile (`NODE_SHA256`,
`UV_SHA256`), not against checksum files from the same host. Two downloads are not checksum-pinned: the
Kiro CLI installer (`https://cli.kiro.dev/install`, pinned by `KIRO_CLI_VERSION` only) and the Chromium
build that `playwright-cli install-browser` fetches (pinned by `PLAYWRIGHT_CLI_VERSION`, which fixes the
browser revision, but Playwright does not verify a checksum). Both come over HTTPS from the vendor.
