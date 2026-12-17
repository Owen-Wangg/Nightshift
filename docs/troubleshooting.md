# Troubleshooting

Start with `ns doctor`. It prints one line per check, `[ok  ]`, `[warn]`, `[FAIL]` or `[info]`, and a `fix:` line under anything that needs action. `ns doctor --quick` skips the check that starts a session (runtime session, storage, keys). The table below is keyed by the text `ns doctor` prints. Replace `<PROFILE>` with your own AWS profile.

## Table of contents

- [ns doctor output](#ns-doctor-output)
- [Common errors](#common-errors)
- [ns exit codes](#ns-exit-codes)
- [Job exit codes](#job-exit-codes)
- [Still stuck](#still-stuck)

## ns doctor output

| Doctor line | Meaning | Fix |
| --- | --- | --- |
| `[FAIL] Settings not found` | `ns onboard` has not run on this machine, or the settings file was removed (`ns offboard` removes it). | Run `ns onboard`. |
| `[FAIL] AWS login` | The saved profile cannot call AWS, usually because the SSO login expired. | `aws sso login --profile <PROFILE>`, then `ns doctor`. |
| `[FAIL] git installed` | `git` is not on your `PATH`. | Install git. `ns exec` and repository detection need it. |
| `[warn] Owner cost tag inactive` | The budget reads 0 until the `Owner` cost allocation tag is active. | A lead runs `ns admin deploy-base` again, or activates `Owner` in the Billing console (Cost allocation tags). |
| `[warn] Budget email not confirmed` | The SNS subscription is pending, so no alert is delivered. | Open the AWS confirmation email and accept it. |
| `[warn] using legacy ~/.kiro-remote` | Your settings still live in the old folder. | `ns migrate`. |
| `Next: ns onboard` (before onboarding) | `ns doctor` found no settings yet. | Run `ns onboard`; in a new account run the lead steps in [Getting started](getting-started.md) first. |
| `[warn] Runtime ...: CREATING` or `UPDATING` | A change is under way, usually right after `ns upgrade`. | Wait a minute or two and run `ns doctor` again. |
| `[FAIL] Runtime ...` with a status other than `READY` | The runtime is in a failed state. | Run `ns upgrade`. If it keeps failing, run `ns onboard` again. |
| `[FAIL] Runtime` followed by an error | `ns` could not read the runtime, for example because it was deleted or your role lacks access. | Run `ns onboard` again. |
| `[warn] Stack ...: UPDATE_IN_PROGRESS (runtime on A, stack parameter B)` | A stack update is running, for example after `ns upgrade --no-wait` or a Ctrl+C during `ns upgrade`. The runtime is still on image A and moves to B when it finishes. | Wait a few minutes and run `ns doctor` again. |
| `[warn] Stack ...: UPDATE_ROLLBACK_COMPLETE` | The last update failed and CloudFormation rolled it back. | Read the stack events in the CloudFormation console, fix the cause, run `ns upgrade`. |
| `[FAIL] Stack ...: <status>` | The stack is in a failed state such as `UPDATE_ROLLBACK_FAILED`. | Read the stack events. Continue the rollback in the console, or run `ns onboard` again. |
| `[warn] Tracked sessions AWS would reject: ID, ...` | `state.json` lists a session ID that AWS refuses (not 33 to 256 characters of letters, digits, `-` and `_`), for example from a damaged file. `ns doctor` still exits 0. | Run the `ns stop --session ID` line under it for each ID. |
| `[warn] Stack ...` with different runtime and stack images | The stack finished but the runtime isn't on its image yet. | Wait a minute, or run `ns upgrade`. |
| `[warn] Image: newer one available (...)` | A lead published a newer agent image. | `ns upgrade`. |
| `[warn] Couldn't check for a newer image` | Reading the `/<prefix>/agent-image-uri` SSM parameter failed. `ns admin build-image` creates it. | Ask a lead whether the image was built, and check that your role can read that parameter. |
| `[FAIL] Upload access for ns exec` | `ns exec` stages files under `exchange/<name>/` in the shared bucket, and your AWS role cannot write there. | Your AWS role needs `s3:PutObject` and `s3:DeleteObject` on that prefix (the check writes a test object and deletes it; `ns fetch` also needs `s3:GetObject`). Ask a lead to grant it. |
| `[info] Couldn't look at the runtime log group` | Your role cannot describe log groups, or the group does not exist yet. | Informational. AgentCore creates the group with the first session. |
| `[warn] Runtime logs are kept forever (and billed)` | The AgentCore-created log group has no retention. | `ns upgrade` sets 30-day retention. |
| `[FAIL] Runtime session` | The short-lived check session could not start or run `ns-remote doctor`. | Read the message. For a login problem, see `AWS login` above. Otherwise try `ns sh "echo hi"` and see [Still stuck](#still-stuck). |
| `[FAIL] Shared storage mounted at /mnt/s3files` | The session started without the shared file system. | Check the developer stack (`<prefix>-dev-<name>`) in CloudFormation and its runtime role. `ns upgrade` re-applies the stack. |
| `[FAIL] Kiro engine: no API key in Token Vault` | Kiro is one of your engines, and its key is missing or cannot be read. | `ns keys` and enter a new Kiro key, or use only Claude (`ns engine claude`). A detached Kiro job without a readable key fails with exit code 3 instead of waiting for a login. |
| `[info] Kiro engine: not set up (no Kiro API key needed for claude)` | You chose only claude at `ns onboard`. Nothing is wrong. | To add Kiro, run `ns keys` and answer `y` to the Kiro question. |
| `[FAIL] Claude engine: ...` (not installed, or the image does not report on Claude Code) | The runtime image has no Claude Code, or is older than the Claude engine. Shown as `[info]` when claude is not one of your engines. | `ns upgrade`. Kiro jobs are not affected. |
| `[FAIL] Claude engine access: Bedrock profile ... not usable (...)` | The one-token call on the default Sonnet profile failed. The reason is in the parentheses. Shown as `[info]` when claude is not one of your engines. | `ns upgrade` for the runtime role's Bedrock permissions, and ask an AWS admin to enable the Anthropic model in this account. Kiro jobs are not affected. |
| `[FAIL] GitHub token in Token Vault` | The GitHub token is missing or cannot be read. | `ns keys`. |
| `[FAIL] GitHub token: <error>` | The stored token has a problem, such as an expiry or a failed lookup (the error text says which). | Create a new fine-grained token and run `ns keys`. |
| `[warn] GitHub token for <login>: couldn't read its expiry date` | The expiry date has a format `ns` does not parse. | Check the expiry under github.com, Settings, Developer settings. |
| `[warn] GitHub token (<login>) expires in N days` | The token expires in under 14 days. | `ns keys` with a new token. |
| `[warn] Token is for <a> but ns is configured for <b>` | The stored token belongs to a different GitHub user than the one saved at onboarding. | `ns keys` with the right token. |
| `[info] Session ...xxxxxx may still be running (billed while idle)` | A session started recently is probably still alive. | `ns stop` when you are done. It also ends on its own after the idle timeout. |
| `N problem(s) found.` | At least one `[FAIL]`. The exit code is 1. | Fix each `fix:` line, then run `ns doctor` again. |

## Common errors

| Issue | Fix |
| --- | --- |
| `Your AWS login has expired` or `Token has expired` | `aws sso login --profile <PROFILE>`. The message names the profile ns used: `--profile`, `$AWS_PROFILE`, or the one saved by `ns onboard` (admin commands too). |
| `Couldn't ... within N seconds (the open, ready, send or begin step waited X s)` | The step named in the message got no answer from the runtime shell. `open`: the WebSocket did not connect. `ready`: the shell did not answer a small check (the first shell of a fresh session waits up to 120 s, later ones 30 s). `send`: the runtime stopped accepting the script (each send waits up to 30 s). `begin`: the script was sent but the command did not start within 90 s. ns sends the script only after the shell answers, in pieces of at most 4 KB. | Run the command again; a session that was just started or stopped may need a minute. If it repeats, `ns doctor`, then `ns stop` and retry. Jobs that already started keep running: `ns status`. |
| `The connection to the runtime closed before the command finished` | The connection dropped and ns could not reattach within 5 minutes. ns reattaches by itself after a close code 1001 and does not repeat output the server replays. | A job keeps running: `ns status`, `ns logs <job>`. |
| A Claude job fails with `AccessDeniedException` from Bedrock, or `ns doctor` reports `Claude engine access` as not usable | The runtime role may not have the Claude statements yet, or model access is off. Run `ns upgrade` so the developer stack's role gets the Bedrock statements, then `ns doctor`. In the AWS account, enable access to the Anthropic models in the Bedrock console (an admin does this once). Calls through a `global.` profile are denied on purpose; ns uses only the `us.` profiles. Kiro jobs are not affected. |
| A Claude job reports throttling (`ThrottlingException`, `Too many requests`) | Bedrock is limiting the account's requests or tokens for that model. `ns run` and `ns resume` retry a throttled job by themselves, up to 3 times, with exponential backoff and full jitter (a random wait of up to 20 s, 40 s, 80 s; at most 3 min; `NS_THROTTLE_RETRIES` in the runtime sets the count, 0 turns it off) and log `[ns] engine throttled, retry N of 3 in S s`. A retry runs only if the failed attempt made no commits and changed no files in the workspace; otherwise the job fails and the log says `not retrying`. If it still stops, `ns resume` the job, run fewer Claude jobs at once (`ns fan` jobs share one session), or try `--model haiku`. An admin can ask AWS for higher Bedrock quotas. |
| `ns status` shows `no credits`, `throttled`, `no auth`, `no quota` or `no access`, with a `ns resume XXXX --engine ...` line | The job's engine stopped it (Kiro credits, throttling or API key, or Bedrock throttling, quota or model access), judged from the end of the log. ns never switches engines by itself. | Fix the cause, or run the printed command to continue on the other engine in a new conversation on the same branch. See [When an engine is unavailable](user-guide.md#when-an-engine-is-unavailable). |
| A Claude job ended with `reason: budget-exceeded` in `result.json` | It reached its spend cap (`--max-usd`, else the `JobMaxUsd` stack parameter, default 20 USD). Its work was saved and pushed. Raise the cap with `ns run --max-usd N` or `JobMaxUsd`, then `ns resume` it. |
| A Claude job ignores the repository's Claude settings, MCP servers or Kiro steering | Intended. Claude jobs load only the user settings and the repository's `CLAUDE.md`, `.claude/CLAUDE.md` and `AGENTS.md`, as notes. See [Choosing an engine](user-guide.md#choosing-an-engine). |
| A `git` command in a job can't get credentials for a repository | The credential helper answers only for the repositories of the jobs on the microVM (`origin` and `upstream` of each workspace). Another repository gets no token. Give the job that repository as its `--repo`. |
| `The claude engine can't use model ...` | With `--engine claude`, `--model` accepts only `sonnet`, `haiku` and `opus` (or the full ids the message lists). A Kiro model name such as `claude-sonnet-4-5` is refused. Drop `--model` or use an alias. |
| `ns onboard` says the name belongs to another person | Two logins reduced to the same short name. Pick another with `--name`. Use `--takeover` only if the stack is yours, for example after your login name changed. |
| `ns` says a stack is `*_IN_PROGRESS` or `*_FAILED` | Wait for the running change. For `ROLLBACK_FAILED`, `DELETE_FAILED` or `UPDATE_ROLLBACK_FAILED`, continue the rollback or delete the stack in the CloudFormation console, then run the command again. |
| `ns admin deploy-base` fails again after a failed first deploy | `ns` removes the leftover bucket when it is empty. If it holds data, `ns` stops and says so. Empty or rename the bucket, then retry. |
| `ns offboard` ends with "incomplete" | The failed steps are listed above that line. Fix the cause (usually permissions) and run `ns offboard` again. Your local settings were kept for that. |
| Job shows "stopped" | A job counts as running while its heartbeat is under 90 s old (`ns-remote` reads the `heartbeat` file; `ns status` and the other S3 readers read `heartbeat-live` first, which the runtime puts to S3 every 60 s, then `heartbeat`; `ns logs` shows `live heartbeat put failed` once if those puts fail), or while the process recorded in the job's `pid` file is alive on the same microVM (so a stalled storage write does not stop it; `ns logs` shows `heartbeat write failed` once). If neither holds, the session ended (`maxLifetime`, or the microVM was replaced) before the job finished. Read it with `ns logs`, then start a new task that continues on the same branch. |
| `ns logs` shows `fetch of ... failed; retry N of 3` | Job setup retries `git fetch` 3 times after waits of 1, 3 and 9 s. The job fails with `could not fetch` only when all four attempts fail: check the repository name and that your GitHub token can read it (`ns doctor`). A permanent failure (HTTP 401 or 404, repository not found, authentication failed, 403 "write access not granted") is not retried and fails at once; a 403 or 404 on upstream adds a hint to name your fork with `ns run --repo OWNER/NAME`, because the token may reach only the fork. |
| `ns status` or `ns logs` says `Couldn't read ... from S3` | Your AWS role can't read `agents/users/<developer>/jobs/` in the bucket (for example `AccessDenied`), or the objects aren't there yet. ns continues through the session, which is slower because it may start a microVM. The S3 copy can also lag the live state by a short time, so a job that just ended may still show `running`. A job with no exit code and no recent heartbeat in S3 shows `stale`: it stopped, or the copy is behind. `ns logs <job>` checks it live. |
| A job ended with exit code 5 | The agent left commits that are not on your fork. `ns logs` names the branch: an `agent/*` branch must be on `origin` under exactly that name and at the same commit (a push to `team/agent/foo` does not count), and commits on any other branch or a detached HEAD must be contained in some `origin` ref. The runner also pushes them to a safety branch (`agent/<topic>-wip` or `agent/safety-<job-id>`, see `result.json` and the `work preserved` log line), so they are on your fork unless the log says `could not preserve the work`. Run `ns resume <job>` and ask the agent to push, or `ns fetch` the work before the session ends. A `warning: the workspace has uncommitted changes` line is only a warning and does not change the exit code. |
| `ns fetch` or `ns-remote workdir` says the workspace was reused by job X | `ns exec` jobs share one workspace per repository. A newer job (X) replaced the files of the job you asked about. Fetch from job X, or from files saved under `/mnt/s3files` by absolute path. |
| A job ended with exit code 124 or 143 | 124: the time limit was reached. 143: the job received SIGTERM (for example when the session was stopped). In both cases the whole process group, including child processes, is stopped (SIGTERM, then SIGKILL after 5 s). |
| A job ended with exit code 4 | Three causes, told apart by `ns logs`. (1) `ns-remote` ended the job because a workspace it needs is gone: `workspace is gone`, `workspace was reused by job X` or `has no workspace on this session`. A `ns resume` of a job whose session ended can't rebuild the workspace, or a newer `ns exec` job replaced it. Start a new `ns run` that names the branch to continue on, or fetch saved files from `/mnt/s3files` by absolute path. (2) `kiro-cli` could not find the `ns-guard` agent (`agent "ns-guard" not found`). The job did not run unguarded. The image's `/opt/ns/guard` or `~/.kiro/agents` is broken. Ask a lead to run `ns admin build-image`, then `ns upgrade`. (3) `run.sh` stopped the job because of the GitHub token: the credential helper failed three times, or GitHub answered HTTP 401 (expired or revoked token). The `[github] ERROR` line in `ns logs` says which. Run `ns keys`, then `ns doctor`. |
| A job ended with exit code 6 | `run.sh` refused to start the guard. The `[guard] ERROR` line in `ns logs` says why. (1) A guard file or the hook is missing: `/opt/ns/guard/hooks/run-guard.sh` is missing or not executable, or one of the agent files under `/opt/ns/guard` is missing (`[guard] ERROR: ... is missing`), or the copy into `~/.kiro/agents` failed. Rebuild the image as for exit code 4. (2) The repository's `.kiro` is a symbolic link. Remove the link from the branch and start the job again. (3) The move that sets aside the repository's Kiro configuration failed: `could not create ~/.ns-quarantine/...` or `could not set aside .kiro/<settings, hooks or agents>`. A repository `.kiro/agents/ns-guard.json` does not cause exit 6 on its own: `run.sh` moves `.kiro/agents` away before it checks, and the check for a same-named file only fires when that move left one behind. See [Project MCP servers, agents and hooks](user-guide.md#kiro-engine-only-repository-mcp-servers-agents-and-hooks). |
| `ns` prints `You appear to be offline, or DNS is failing`, `Your AWS login has expired`, `AWS rejected your credentials` or `The ns stack or runtime was not found` and exits 2 | `ns` gives up on AWS after about 20 seconds (connections time out after 5) and prints one line without a traceback. Check the connection, run `aws sso login --profile <PROFILE>`, or run `ns onboard` when the stack is missing. Jobs that already started keep running: `ns status`. `ns logs` and `ns wait` stop at once on these, and `ns logs` also stops after 2 minutes of failed reconnects. |
| `ns: unexpected error: ... (set NS_DEBUG=1 for the traceback)` | `ns` hit an error it has no specific message for. It prints one line and exits 2. Run the command again with `NS_DEBUG=1` set to see the traceback, and include it when you report the problem. |
| `ns status` notes `time limit in 25m`, and the log has `warning: this job's time limit is in 30 minutes` | The runtime warns 30 and 10 minutes before the job's time limit (which is shortened when the session's 8 hours are nearly used). Commit and push before it; at the limit the job stops with exit 124 and its uncommitted work goes to a safety branch. |
| A job fails at start with `could not open ... worktrees/.../gitdir` | Fixed: worktree add, prune and remove on one repository now run under a file lock (waits up to 2 min) and retry once. If you still see it, report it with `ns logs`. |
| A job ended after 7 h 30 min | Jobs stop at `NS_JOB_TIMEOUT`, set by the `JobTimeoutSeconds` stack parameter (default 27000 s, at most 28800 s). See the deployment guide to change it, and keep it at least 1800 s below `MaxLifetimeSeconds`. Split the work. |
| Output is missing after the connection dropped | Run `ns logs <job>`. Output is read in numbered, checksummed blocks, and missing blocks are requested again. This needs an image built with that feature: ask a lead to run `ns admin build-image`, then run `ns upgrade`. |
| `aws` or `cdk` calls inside a session fail with `UnauthorizedOperation` or `AccessDenied` | Expected with the default `--aws-access none`. See [AWS access in the session](user-guide.md#aws-access-in-the-session). |
| `exec format error` during an image build | The image is arm64. Use `ns admin build-image`, which builds on an arm64 CodeBuild machine. For a local build on another architecture, run `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes` first. |
| `ns exec "..."` gets the command wrong on Windows | Windows PowerShell 5.1 mangles double quotes inside an argument to a native program. Use single quotes inside the command (`ns exec "echo 'a b'"`), or use PowerShell 7 or `cmd`. |
| PowerShell shows `NativeCommandError` and `$?` is false although `ns` worked | PowerShell 5.1 treats any native stderr text as an error when stderr is redirected. On Windows, `ns` therefore prints progress lines (`Job ...`, `Uploaded ...`) to stdout. Errors still go to stderr with exit code 2. Set `NS_PROGRESS=stderr` to move progress back, for example to keep it out of `ns sh` output you pipe. |

## ns exit codes

What the `ns` command itself returns, read from the client code. `ns run`, `ns resume`, `ns exec` and `ns logs` return the job's own code, so the [job exit codes](#job-exit-codes) below show up here too.

| Code | Meaning |
| --- | --- |
| 0 | Success. Also `--help`, a `--dry-run`, and `ns run --bg` once the job started. For a job command, the job exited 0. |
| 1 | The command ran and reports a failure: a job failed, `ns doctor` found a problem, a `ns shard` shard failed, a `ns flow` did not end integrated, a `ns fan --stop-when-done` timed out, lost its S3 reads, found a dead job or could not stop the session, `ns stop --all` or `ns pool start` could not stop or warm a session, or a `ns offboard` step failed. Also the code of a job whose own code is above 255. |
| 2 | `ns` refused or hit an error and printed one `ns: ...` line: a usage error from the argument parser or an input ns rejects, input closed when ns needs to ask something, an AWS error, an expired login (the line names the fix), offline or DNS failure, a missing stack or runtime (`ns onboard`), or an unexpected error (`NS_DEBUG=1` shows the traceback). `ns merge` and `ns ship` also use it for a branch that is not on the fork and for tests that did not run. |
| 7, 8, 9 | `ns merge`, and `ns ship` and `ns flow` through it: 7 branches left in conflict, 8 a merge would have committed conflict markers, 9 the tests failed on the merged branch (nothing pushed). |
| 124 | `ns wait --timeout` ran out while jobs still ran. As a job code: the job time limit. |
| 125 | `ns wait`, `ns logs` and `ns run` for a job that was stopped (its session ended), when no job failed. |
| 128 + N | A job killed by signal N. 143 is SIGTERM, which `ns cancel` sends. |
| 130 | Ctrl+C. `ns` stops waiting; the jobs keep running. |
| other | `ns exec` returns the command's own code. A `ns run` job can also return 3 to 6 from the next table. |

## Job exit codes

The code is in `ns status` and ends `ns logs`. `kiro/ns-remote` and `kiro/run.sh` produce these:

| Code | Meaning |
| --- | --- |
| 0 | The job finished and, for `ns run` and `ns resume`, its commits are on your fork. |
| 1 | Default before the job finishes; also what the agent or command itself returned. `ns exec` jobs return the command's own code. |
| 2 | `ns-remote` could not run the job (for example an invalid repository, a branch that does not exist, your fork not reachable, `could not fetch`) or hit an unexpected error. The `error:` line in `ns logs` says which. |
| 3 | `run.sh`: no Kiro API key could be fetched from Token Vault and the job has no terminal. Run `ns keys`, then `ns doctor`. |
| 4 | A workspace is gone or reused, `kiro-cli` could not find the `ns-guard` agent, or the GitHub token check in `run.sh` failed (see the exit code 4 row above). |
| 5 | The agent left commits that are not on your fork. See the exit code 5 row above. |
| 6 | `run.sh` refused to start the guard. See the exit code 6 row above. |
| 7, 8, 9 | `ns merge` only (and the integrate step of `ns flow`): 7 branches left in conflict, 8 a merge would have committed conflict markers, 9 the tests failed on the merged branch. See [ns merge](merge.md#exit-codes). |
| 124 | The job time limit was reached (7 h 30 min by default, `JobTimeoutSeconds`). |
| 128 + N | The job got signal N, for example 143 for SIGTERM. |

Any other code is the agent's or the command's own. Saving work to a safety branch and writing `result.json` never changes the code.

## Still stuck

- `ns sh "<command>"` runs a raw command on the microVM for debugging.
- Short log streams named `runtime-logs-ns-<dev>-<uuid>` that last a few seconds are `ns status`, `ns logs` or `ns doctor` using a short-lived session when no current session is running. `ns status` and `ns logs` of a finished job read S3 first and only start one if that fails or the job is still running. `ns` stops it afterwards. If it can't, it prints `Couldn't end the short-lived session` with the ID; run `ns stop --session <id>`.
- Runtime logs are in CloudWatch Logs under `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT`.
- Problems with the shared base stack or the image build are in the [Deployment Guide](deployment-guide.md).
- For a suspected leak or misuse, follow the [incident runbook](security-guide.md#incident-runbook).
