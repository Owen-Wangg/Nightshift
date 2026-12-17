# Deployment Guide

## Table of contents

- [ns: setting up an account (leads)](#ns-setting-up-an-account-leads)
- [Session lifecycle](#session-lifecycle-idle-timeout--max-duration)
- [Cost expectations](#cost-expectations)
- [Troubleshooting](#troubleshooting)

## ns: setting up an account (leads)

Once per AWS account and Region, from a clone of this repository (still no Docker or Node.js needed).

**Supported Regions.** `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1` and `ca-central-1`. The base template maps AgentCore Availability Zone IDs for these six only, so any other Region (`ca-west-1` too) fails in CloudFormation. `ns onboard` and `ns admin deploy-base` both check the Region before any change, so an unsupported Region stops with a clear message.

```bash
uv tool install ./ns                                         # from the repository root (or use the git URL in the User Guide)
ns admin deploy-base --profile <PROFILE> --region <REGION>   # roughly 6 minutes
ns admin build-image --profile <PROFILE> --region <REGION>   # roughly 3 minutes, on an arm64 CodeBuild machine
# Optional: add your team's own steering files (see the team steering bundle in the Modification Guide)
# ns admin build-image --team-steering ./team-steering --profile <PROFILE> --region <REGION>
```

**Engines.** Developers choose Claude Code on Amazon Bedrock (the default) or Kiro, or both, when they run `ns onboard`. For Claude, an admin must enable access to the Anthropic models (Sonnet, Haiku and Opus) in Amazon Bedrock in the account. By default ns calls Bedrock in `ca-central-1` through `us.` cross-Region inference profiles, so those profiles and their destination Regions must be allowed by your organization's policies; `global.` profiles are denied by the runtime role. The developer stack parameters `BedrockRegion` (default `ca-central-1`) and `BedrockProfilePrefix` (`us`, `eu`, `apac` or `ca`; default `us`) change the Region and the profile geography; only the stack parameters set them, no `ns` option does, and `ns onboard` and `ns upgrade` keep them. The role may invoke `anthropic.claude-*` foundation models in any Region, but only through the three pinned inference profiles. See the [data residency table](security-guide.md#claude-engine-data-residency-iam-and-guard). For Kiro, each developer needs a Kiro Pro+ subscription and an API key.

All durations in this guide and the User Guide ("about 6 minutes", "4 to 5 minutes") are approximate. They are rough figures from earlier runs, not measurements or guarantees, and vary with the Region and AWS load.

`deploy-base` creates the `ns-base` stack (`--prefix` changes the `ns` name prefix):

- a VPC with private subnets and one NAT gateway, with flow logs for rejected traffic;
- an S3 bucket (versioned, encrypted, public access blocked, HTTPS only; `exchange/` and `build/` objects expire after 7 days, objects under `agents/users/` after 35 days, and replaced versions after 1 to 30 days depending on the prefix) with an S3 Files file system on it;
- an ECR repository that scans on push, keeps the 100 most recent images (so a runtime pinned to an older build keeps working) and expires untagged ones after 14 days. Its tags are immutable (`IMMUTABLE_WITH_EXCLUSION`) except `latest` and `git-*-dirty`, so a `build-<number>` tag can never point at a different image;
- the CodeBuild project that builds the image.

`build-image` packages the files the Dockerfile copies (an allow-list: `Dockerfile`, `run.sh`, `ns-remote`, `healthcheck.py`, `pip-constraints.txt`, `git-credential-tokenvault`, `guard/`, `steering/`, `team-steering/` (only with `--team-steering`) and `ns-lock/` (a copy of `ns/pyproject.toml` and `ns/uv.lock`), never dotfiles, `project.md` or stray folders; `kiro/.dockerignore` lists the same), uploads them as `build/<random id>.zip` so builds started together cannot swap sources, and builds on CodeBuild. After all its pushes succeed, the CodeBuild project itself writes the new `build-<number>` URI to the `/<prefix>/agent-image-uri` SSM parameter (`/ns/agent-image-uri` with the default prefix) (its role may write that one parameter only, and the build never moves the parameter to a lower build number). The command then checks the parameter and only writes it if it is missing or older, so a CLI that was interrupted (Ctrl+C prints the build id and says the build continues) does not leave the parameter behind the registry. `ns onboard` uses that tag for new developers, and `ns upgrade` moves existing ones to it. Rebuild after changing the Dockerfile, scripts or steering.

**Warm uv cache.** The image installs Python 3.12 and 3.10 with uv and fills uv's cache (`UV_CACHE_DIR=/home/agent/.cache/uv`, set in the image environment) with Nightshift's locked dependencies for both versions, including the dev group (pytest, pytest-xdist, ruff). `uv sync` or `uv run` in a fresh clone of this repository then links packages from the cache instead of downloading them. `ns/pyproject.toml` and `ns/uv.lock` are outside the image build context (`kiro/`), so they must be in `kiro/ns-lock/`. `ns admin build-image` puts the two files of your checkout there in the zip (as `ns-lock/`), and CI copies them into `kiro/ns-lock/` before `docker build` (the folder is git-ignored). The image therefore always carries the lock of the commit being built, and nothing is downloaded from a moving ref. If the files are missing, the build fails with a message that says so; `--build-arg NS_LOCK_REQUIRED=0` skips the warm-up with a warning instead. The image grows by the size of the cache and the second Python; the build prints the cache size (`du -sh`). Chromium for the browser tests is already in the image (`playwright-cli install-browser chromium`), so nothing is downloaded at the first browser test.

**Tracing and rolling back an image.** Each build gets three tags: `build-<number>` (the one `ns upgrade` uses), `latest`, and `git-<12 characters of the commit SHA>-s<8 characters>` of the repository that holds `kiro/`, which `build-image` prints when it finishes. The `-s` part is a hash of the steering files that go into the image, because the team steering files come from a folder outside the repository, so the commit alone does not say what the image holds. `build-image` lists each steering file with the start of its hash. If the source has uncommitted changes, `build-image` refuses to build unless you pass `--allow-dirty`; the tag then ends in `-dirty`. If the source isn't in a git repository there is no git tag. `--source <folder>` builds from another image source folder (default: `kiro/` in this repository). Because tags are immutable, rebuilding the same commit and steering files keeps the git tag on the first image (the build log says so; use `build-<number>` for the newer one), while a `-dirty` tag moves to the newest build. `ns upgrade` and `ns doctor` show the build running as `build-7 (git-1a2b3c4d5e6f)`. They read the tags from ECR, so developers' AWS roles need `ecr:DescribeImages` on the `<prefix>-agent` repository; without it only `build-7` is shown. To roll back, run `ns upgrade --image build-7` (or `--image git-1a2b3c4d5e6f-s0a1b2c3d`). `--image latest` is refused: that tag moves with every build, so a runtime on it would never update. Build numbers are compared as numbers: `ns upgrade` without `--image` refuses to move a runtime to a lower build than the one it runs, and `ns doctor` says "newer one available" only when the published build number is higher ("ahead of the published image" when it is lower, "pinned" when the runtime is on a tag without a build number). The SSM parameter keeps pointing at the latest build, so a plain `ns upgrade` moves forward again. When the stack is already on the target image, `ns upgrade` (with or without `--no-wait`) says "Already up to date" and starts no update. The registry keeps the 100 most recent images, which limits how far back you can go.

**Names.** The name `base` is reserved (a developer stack called `<prefix>-dev-base` would equal the base stack of the prefix `<prefix>-dev`); `ns onboard` refuses it and `developer.yaml` rejects it. `ns onboard` derives your short name from your AWS login (`Jane.Doe` becomes `jane-doe`) and records your login on the stack as the `NsIdentity` tag. If someone else's login reduces to the same name, onboarding stops before it touches their runtime or keys; pick another with `--name`. `--takeover` overrides the check, for example after your login name changed.

**Runtime name clashes.** The runtime name is the prefix and the developer name joined with `_` (hyphens become underscores), so prefix `ns-a` with developer `b` and prefix `ns` with developer `a-b` would both be `ns_a_b`. `ns onboard` refuses a new name whose runtime name another stack already uses, before it stores any key or changes anything, and asks you to pick another `--name`. The check needs permission to list AgentCore runtimes; without it, the check is skipped and the deploy itself fails on the duplicate name.

**Waiting for CloudFormation.** `ns admin deploy-base`, `ns onboard` and `ns upgrade` follow the stack events. A throttled or dropped status call is retried (4 tries, waits of 5 s, 10 s and 15 s) instead of aborting. After 60 minutes of waiting, ns stops with a message to check the stack in CloudFormation; the change itself keeps running.

**Cost guardrails.** `ns onboard --monthly-budget <USD> --budget-email <address>` (off by default) sets the `MonthlyBudgetUsd` and `BudgetAlertEmail` parameters of the developer stack, which then also creates a monthly budget on the `Owner` tag, an SNS topic with the email subscription and two CloudWatch alarms on runtime memory use (daily, default 128 GB-hours; hourly, default 12 GB-hours). `BudgetAlertEmail` is the one address for all alerts. Without the options, `ns onboard` asks for the amount (suggested 100, `0` for none) and the email on a terminal, and never resets a budget that is already set. New stacks get the alarm defaults above; existing stacks keep theirs, except that `ns upgrade --monthly-budget` on a stack whose guardrails were off sets both thresholds to fit its `MemoryMiB` (12 and 128 at 8192 MiB, scaled for other sizes). `ns upgrade` changes them later (`--monthly-budget 0` removes them) and keeps the current values when the options are left out. A Bedrock budget (account wide, because Bedrock spend carries no `Owner` tag) exists only when you add `--bedrock-budget <USD>`; `--monthly-budget` does not create it. `ns admin deploy-base` activates the `Owner` and `Project` cost allocation tags (it prints the Billing console step if the account refuses), and each address must confirm its SNS subscription. Budgets and alarms only send email: there is no hard spend cap, and Kiro credits are capped in the Kiro account, outside AWS. Details are in the [Security Guide](security-guide.md#cost-guardrails) and the [User Guide](user-guide.md#cost-guardrails).

**AWS access in sessions.** `ns onboard --aws-access none|view` (default `none`) sets what the runtime role may do with AWS. `none` leaves the role with only what ns needs, so `aws` and `cdk` calls that reach AWS fail. `view` attaches the AWS managed policy `ViewOnlyAccess` plus a deny on listing other developers' folders in the shared bucket, so the agent can list and describe resources, never change them. It sets the `AwsAccess` parameter of the developer stack. `ns upgrade --aws-access <value>` changes it later, and `ns upgrade` without the option keeps the current value. Running sessions pick it up after `ns stop`. Details are in the [Security Guide](security-guide.md#aws-access-in-the-session) and the [User Guide](user-guide.md#aws-access-in-the-session).

**Output you can trust.** `ns logs`, `ns run` and `ns exec` read job output in numbered, checksummed blocks, and ask again for any block that went missing when the connection dropped. This needs an image built after these changes (`ns admin build-image`, then `ns upgrade`); older images still work through a stream that can't detect lost output.

**Removing a developer:** they run `ns offboard` (`--delete-files` also removes their stored files). When the stack is already gone, no stack tag is left to check, so ns deletes a Token Vault key provider only if it carries this user's `NsIdentity` tag (or, on a provider without that tag, an `Owner` tag equal to the developer name). Otherwise it reports a problem, keeps the local settings and exits 1. It also deletes the runtime's log group, which AgentCore created outside the stack; without the `logs:DeleteLogGroup` permission it prints the `aws logs delete-log-group` command instead. If a step fails, the others still run, the failures are listed, and your local settings stay so you can run it again. **Removing everything:** offboard every developer, delete the `ns-base` stack, then empty and delete the bucket, which is kept on purpose.

### Cleanup and retained resources (ns)

Order: every developer runs `ns offboard`, then a lead deletes the `ns-base` stack. These stay behind on purpose or because AWS creates them outside the stacks:

| Resource | Why it stays | Remove it |
| --- | --- | --- |
| S3 bucket `<prefix>-agents-<account>-<region>` | `DeletionPolicy: Retain`, holds job logs and files | Empty it (all versions), then delete it |
| SSM parameter `/<prefix>/agent-image-uri` | Written by the image build (and `ns admin build-image`), not by a stack | `aws ssm delete-parameter` |
| Log groups `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT` | Created by AgentCore, not by a stack; `ns offboard` deletes the developer's own | Delete in CloudWatch Logs |
| Token Vault keys and workload identities | Only removed by `ns offboard` | Run `ns offboard`, or delete them with `aws bedrock-agentcore-control` |

## Session Lifecycle (Idle Timeout & Max Duration)

Each session runs in its own microVM. Two timeouts control how long it stays alive:

| Setting | AgentCore default | ns default | Range | Description |
|---------|---------|---------|-------|-------------|
| `idleRuntimeSessionTimeout` | 900s (15 min) | 3600s | 60–28800s | Time a session can sit idle before the microVM shuts down |
| `maxLifetime` | 28800s (8 hours) | 28800s | 60–28800s | Absolute max lifetime per microVM instance |

When either timeout fires, the microVM terminates but the filesystem persists. Resuming the same session ID provisions a fresh microVM with the same storage.

### Configure with ns

`ns onboard --idle-timeout <seconds>` sets the idle timeout (default 3600). A new stack gets `MaxLifetimeSeconds=28800`. No `ns` option changes it, and a re-run of `ns onboard` or `ns upgrade` keeps the value the stack has.

### Developer stack parameters

The parameters of `<prefix>-dev-<name>` (`developer.yaml`), the `ns` option that sets each, and what a later `ns onboard` or `ns upgrade` does with it. "Kept" means the stack's current value stays; "reset" means CloudFormation applies the template default (or Nightshift's fixed value).

| Parameter | Default | Set by | `ns upgrade` | Re-run of `ns onboard` |
|-----------|---------|--------|--------------|------------------------|
| `Prefix`, `DeveloperName`, `RuntimeName` | `ns`, none, none | `--prefix`, `--name` | Kept | Same values |
| `GitHubUsername`, `GitUserName`, `GitUserEmail` | none, `Agent`, `agent@example.com` | The GitHub token's login and your `git config` | Kept | Taken again from the token and `git config` |
| `ImageUri` | none | The `/<prefix>/agent-image-uri` parameter (`--image` on upgrade) | Moved to the newest build, or `--image` | The newest build |
| `MemoryMiB` | 8192 (1024, 2048, 4096 or 8192) | `ns onboard --memory` | Kept | Set from the option |
| `IdleTimeoutSeconds` | 3600 | `ns onboard --idle-timeout` | Kept | Set from the option (default 3600) |
| `MaxLifetimeSeconds` | 28800 | CloudFormation only | Kept | Kept |
| `AwsAccess` | `none` | `--aws-access` | Kept, or changed with the option | Set from the option |
| `MonthlyBudgetUsd`, `BudgetAlertEmail` | 0, empty | `--monthly-budget`, `--budget-email` | Kept, or changed with the options | Kept, or changed with the options |
| `ActivityAlarmGbHours` | 128 | CloudFormation only | Kept | Kept |
| `ActivityAlarmHourlyGbHours` | 12 | CloudFormation only | Kept | Kept |
| `JobTimeoutSeconds` | 27000 (7 h 30 min), 60–28800 | CloudFormation only | Kept | Kept |
| `JobMaxUsd` | 20 | CloudFormation only | Kept | Kept |
| `BedrockBudgetUsd` | 0 (no Bedrock budget); above 0 makes an account-wide budget, needs `BudgetAlertEmail` | `--bedrock-budget` | Kept, or changed with the option | Kept, or changed with the option |
| `BedrockRegion`, `BedrockProfilePrefix` | `ca-central-1`, `us` (`us`, `eu`, `apac` or `ca`) | CloudFormation only | Kept | Kept |

The two alarm thresholds assume an 8 GB session (`MemoryMiB` 8192). With a smaller `MemoryMiB`, a session needs proportionally more use before they fire, so lower them for a smaller runtime.

### Change the maximum lifetime of an existing runtime

CloudFormation owns the runtime, so change the stack parameter. This keeps every other parameter and the current template (replace `<STACK>` with `<prefix>-dev-<name>`, which is `ns-dev-<name>` by default):

```bash
aws cloudformation update-stack --stack-name <STACK> --use-previous-template \
  --capabilities CAPABILITY_IAM --region <REGION> --profile <PROFILE> \
  --parameters ParameterKey=MaxLifetimeSeconds,ParameterValue=14400 \
    ParameterKey=Prefix,UsePreviousValue=true ParameterKey=DeveloperName,UsePreviousValue=true \
    ParameterKey=RuntimeName,UsePreviousValue=true ParameterKey=GitHubUsername,UsePreviousValue=true \
    ParameterKey=GitUserName,UsePreviousValue=true ParameterKey=GitUserEmail,UsePreviousValue=true \
    ParameterKey=ImageUri,UsePreviousValue=true ParameterKey=MemoryMiB,UsePreviousValue=true \
    ParameterKey=IdleTimeoutSeconds,UsePreviousValue=true ParameterKey=AwsAccess,UsePreviousValue=true \
    ParameterKey=MonthlyBudgetUsd,UsePreviousValue=true ParameterKey=BudgetAlertEmail,UsePreviousValue=true \
    ParameterKey=ActivityAlarmGbHours,UsePreviousValue=true \
    ParameterKey=ActivityAlarmHourlyGbHours,UsePreviousValue=true ParameterKey=JobTimeoutSeconds,ParameterValue=12600 \
    ParameterKey=JobMaxUsd,UsePreviousValue=true ParameterKey=BedrockRegion,UsePreviousValue=true \
    ParameterKey=BedrockProfilePrefix,UsePreviousValue=true ParameterKey=BedrockBudgetUsd,UsePreviousValue=true
```

Every parameter of the stack must be listed (see `aws cloudformation describe-stacks`). CloudFormation resets any parameter you leave out to its template default. `ns onboard` and `ns upgrade` keep the new values.

`JobTimeoutSeconds` (default 27000 s, 7 h 30 min) sets how long one job may run. Keep it at least 1800 s below `MaxLifetimeSeconds`, so the runner can save the work before the platform ends the session. That is why the example sets it to 12600 together with `MaxLifetimeSeconds=14400`. Only the stack parameters change these two values; no `ns` option does. A re-run of `ns onboard` or `ns upgrade` keeps both values, and both commands first check the stack's current values: if `MaxLifetimeSeconds` is lower than `JobTimeoutSeconds` + 1800 they stop with an error before changing anything (before `ns onboard` stores keys). Fix it by editing the two parameters in CloudFormation as above, then run the command again.

`JobMaxUsd` (default 20, at least 0.01) is the spend cap of one Claude job in US dollars. The runtime gets it as `NS_CLAUDE_MAX_USD` and passes it to Claude Code as `--max-budget-usd`; `ns run --max-usd N` sets another cap for one job. The figure is estimated from tokens, so it is approximate. A job that reaches it stops, saves and pushes its work, and records `reason: budget-exceeded` in `result.json`. Change it with the same `update-stack` call as above (`ParameterKey=JobMaxUsd,ParameterValue=10`).

Do not change the runtime with `aws bedrock-agentcore-control update-agent-runtime` on its own. That call replaces the whole runtime configuration, so it also needs the artifact and the role ARN, and anything you leave out (environment variables, network configuration, file system mount) can be reset. If you must use it, run `get-agent-runtime` first and repeat every existing value in the call. The next stack update then overwrites the change.

### Common patterns

These are general suggestions. The 4 h and 30 min lifetimes can only be set with the CloudFormation procedure above; `ns onboard --idle-timeout` sets the idle timeout only.

| Use case | Idle timeout | Max lifetime |
|----------|--------------|--------------|
| Interactive coding | 15 min | 4–8 hours |
| Long refactors / migrations | 30 min | 8 hours (max) |
| Quick one-shot tasks | 5 min | 30 min |
| Cost-conscious dev/test | 2–5 min | 15–30 min |

### Notes

- The idle timer resets every time you invoke or interact with the session.
- `maxLifetime` never resets — it's a hard cap from when the microVM was created.

Reference: [AgentCore Lifecycle Settings docs](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-lifecycle-settings.html)

## Cost expectations

This guide gives no prices. They change and differ by Region, and this repository cannot check them. Use the [AWS Pricing Calculator](https://calculator.aws/) and each service's pricing page.

### Verified from the templates and image

**Fixed resources**, present from `ns admin deploy-base` until the stack is deleted, whether or not anyone uses them (`base.yaml`):

- One NAT gateway with an Elastic IP, shared by every developer. The template calls it the main fixed cost. All outbound traffic from sessions goes through it.
- An S3 Files file system with two mount targets.
- The S3 bucket. It is versioned and retained, so old versions and `agents/users/` data keep costing until you remove them. `exchange/` objects expire after 7 days.
- The ECR repository, which keeps up to 100 images and expires untagged ones after 14 days.
- Two log groups (VPC flow logs of rejected traffic, and image builds) kept for `LogRetentionDays` (default 30).

**Per developer** (`developer.yaml`):

- One AgentCore runtime with `MemoryMiB` of 1024, 2048, 4096 or 8192 (default 8192), 1 vCPU per 4 GB. The parameter description says sessions can burst to 4 times the baseline.
- A session ends after `IdleTimeoutSeconds` idle (default 3600) or `MaxLifetimeSeconds` (at most 8 hours). `ns doctor` warns of a session "billed while idle"; `ns stop` ends it.
- A runtime log group created by AgentCore. `ns onboard` and `ns upgrade` set 30-day retention. Until then it is kept forever. `ns offboard` deletes it.
- Two Token Vault API key providers and one workload identity. This repository does not say what they cost.

**Per image build** (`ns admin build-image`): one source zip in the bucket's `build/` prefix (expires after 7 days) and one CodeBuild run on `BUILD_GENERAL1_LARGE` with `aws/codebuild/amazonlinux-aarch64-standard:3.0`, with a 30-minute timeout and a local Docker layer cache (`LOCAL_DOCKER_LAYER_CACHE`), so a rebuild after a small change reuses earlier layers. The LARGE size and the cache exist only after `ns admin deploy-base` has updated the stack, so run it once after upgrading ns; until then builds use the old settings. `ns admin build-image` prints the seconds each CodeBuild phase took. The Dockerfile downloads Node.js, uv, the Playwright CLI and the Kiro CLI, and installs system packages, so builds use outbound traffic.

**Jobs:** `ns exec` uses no AI (no Bedrock or Kiro usage) but still uses session time. A job stops after 7 h 30 min by default (`JobTimeoutSeconds`, at most 8 hours).

### Estimates to check

Nothing below is verified here.

- The monthly total of the fixed resources. Work it out from NAT gateway, S3 Files and mount target prices in your Region.
- The hourly cost of a session at each memory size, and how much of the burst you use. Read the AgentCore Runtime pricing page, then compare with a real bill after a trial week.
- The size of the agent image and its ECR storage. Read it with `aws ecr describe-images` after the first build. The image includes Chromium libraries, Node.js, the AWS CLI and a Python toolchain, so expect it to be large.
- NAT data processing for package downloads and git clones.
- Amazon Bedrock usage of the Claude engine, which is billed to your AWS account (check your Bedrock pricing and quotas), and Kiro credits and subscription limits, which are billed outside AWS.
- Cost allocation. `base.yaml` tags some resources with `Project`, but not every resource has been checked. Review Cost Explorer for untagged spend.

## Troubleshooting

For what `ns doctor` prints, see the [Troubleshooting guide](troubleshooting.md). Common problems:

| Issue | Fix |
|-------|-----|
| `ns onboard` says the name belongs to another person | Two logins reduced to the same short name. Pick another with `--name`; use `--takeover` only if the stack is really yours (for example your login name changed). |
| `ns` says a stack is `*_IN_PROGRESS` or `*_FAILED` | Wait for the running change. For `ROLLBACK_FAILED`, `DELETE_FAILED` or `UPDATE_ROLLBACK_FAILED`, continue the rollback or delete the stack in the CloudFormation console, then run the command again. |
| `ns admin deploy-base` fails again after a failed first deploy | ns removes the leftover bucket when it is empty. If it holds data, ns stops and tells you; empty or rename the bucket, then retry. |
| `ns offboard` ends with "incomplete" | The failed steps are listed above that line. Fix the cause (usually permissions) and run `ns offboard` again; your local settings were kept for that. |
| `ns doctor` warns "Runtime logs are kept forever" | Run `ns upgrade`; it sets 30-day retention on the runtime log group. |
| `exec format error` during build | `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes` |
| `Your AWS login has expired` / `Token has expired` | `aws sso login --profile <PROFILE>`. |
| `ns exec "..."` gets the command wrong on Windows | Windows PowerShell 5.1 mangles double quotes inside an argument to a native program. Use single quotes inside the command (`ns exec "echo 'a b'"`), or use PowerShell 7 or `cmd`. |
| `Unable to get mapping for AgentCoreAZs` (CloudFormation) | `deploy-base` was run in a Region the base template does not support. Use one of the supported Regions listed above. The failed stack holds nothing; delete it and deploy again. |
| Job shows "stopped" | The session ended (`maxLifetime`, or the microVM was replaced) before the job finished. Read its log with `ns logs`, then start a new task that continues on the same branch. |
