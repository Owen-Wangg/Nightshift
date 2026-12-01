# Deployment Guide

## Table of contents

- [kr: setting up an account (leads)](#kr-setting-up-an-account-leads)
- [Session lifecycle](#session-lifecycle-idle-timeout--max-duration)
- [Troubleshooting](#troubleshooting)

## kr: setting up an account (leads)

Once per AWS account and Region, from a clone of this repository (still no Docker or Node.js needed):

```bash
uv tool install ./kr                                         # from the repository root (or use the git URL above)
kr admin deploy-base --profile <PROFILE> --region <REGION>   # about 6 minutes
# Copy organization steering docs into kiro/steering/ first (see "Copy the steering docs first" below)
kr admin build-image --profile <PROFILE> --region <REGION>   # about 3 minutes, on an arm64 CodeBuild machine
```

`deploy-base` creates the `kr-base` stack (`--prefix` changes the `kr` name prefix):

- a VPC with private subnets and one NAT gateway, with flow logs for rejected traffic;
- an S3 bucket (versioned, encrypted, public access blocked, HTTPS only; `exchange/` objects expire after 7 days) with an S3 Files file system on it;
- an ECR repository that scans on push, keeps the 100 most recent images (so a runtime pinned to an older build keeps working) and expires untagged ones after 14 days;
- the CodeBuild project that builds the image.

`build-image` packages `kiro/`, builds it on CodeBuild, and publishes the image tag in the `/kr/agent-image-uri` SSM parameter. `kr onboard` uses that tag for new developers, and `kr upgrade` moves existing ones to it. Rebuild after changing the Dockerfile, scripts or steering.

**Names.** `kr onboard` derives your short name from your AWS login (`Jane.Doe` becomes `jane-doe`) and records your login on the stack as the `KrIdentity` tag. If someone else's login reduces to the same name, onboarding stops before it touches their runtime or keys; pick another with `--name`. `--takeover` overrides the check, for example after your login name changed.

**AWS access in sessions.** `kr onboard --aws-access none|view` (default `none`) sets what the runtime role may do with AWS. `none` leaves the role with only what kr needs, so `aws` and `cdk` calls that reach AWS fail. `view` attaches the AWS managed policy `ViewOnlyAccess` plus a deny on listing other developers' folders in the shared bucket, so the agent can list and describe resources, never change them. It sets the `AwsAccess` parameter of the developer stack. `kr upgrade --aws-access <value>` changes it later, and `kr upgrade` without the option keeps the current value. Running sessions pick it up after `kr stop`. Details are in the [Security Guide](security-guide.md#aws-access-in-the-session) and the [User Guide](user-guide.md#aws-access-in-the-session).

**Output you can trust.** `kr logs`, `kr run` and `kr exec` read job output in numbered, checksummed blocks, and ask again for any block that went missing when the connection dropped. This needs an image built after these changes (`kr admin build-image`, then `kr upgrade`); older images still work through a stream that can't detect lost output.

**Removing a developer:** they run `kr offboard` (`--delete-files` also removes their stored files). If a step fails, the others still run, the failures are listed, and your local settings stay so you can run it again. **Removing everything:** offboard every developer, delete the `kr-base` stack, then empty and delete the bucket, which is kept on purpose.

### Cleanup and retained resources (kr)

Order: every developer runs `kr offboard`, then a lead deletes the `kr-base` stack. These stay behind on purpose or because AWS creates them outside the stacks:

| Resource | Why it stays | Remove it |
| --- | --- | --- |
| S3 bucket `<prefix>-agents-<account>-<region>` | `DeletionPolicy: Retain`, holds job logs and files | Empty it (all versions), then delete it |
| SSM parameter `/<prefix>/agent-image-uri` | Created by `kr admin build-image`, not by a stack | `aws ssm delete-parameter` |
| Log groups `/aws/bedrock-agentcore/runtimes/<runtime-id>-DEFAULT` | Created by AgentCore, not by a stack | Delete in CloudWatch Logs |
| Token Vault keys and workload identities | Only removed by `kr offboard` | Run `kr offboard`, or delete them with `aws bedrock-agentcore-control` |

## Session Lifecycle (Idle Timeout & Max Duration)

Each session runs in its own microVM. Two timeouts control how long it stays alive:

| Setting | Default | Range | Description |
|---------|---------|-------|-------------|
| `idleRuntimeSessionTimeout` | 900s (15 min) | 60–28800s | Time a session can sit idle before the microVM shuts down |
| `maxLifetime` | 28800s (8 hours) | 60–28800s | Absolute max lifetime per microVM instance |

When either timeout fires, the microVM terminates but the filesystem persists. Resuming the same session ID provisions a fresh microVM with the same storage.

### Configure with kr

`kr onboard --idle-timeout <seconds>` sets the idle timeout (default 3600). The maximum lifetime is the `MaxLifetimeSeconds` parameter of your developer stack (`<prefix>-<name>`); change it with a CloudFormation stack update.

### Change on an existing runtime

```bash
aws bedrock-agentcore-control update-agent-runtime \
  --agent-runtime-id <RUNTIME_ID> \
  --lifecycle-configuration '{"idleRuntimeSessionTimeout": 1800, "maxLifetime": 14400}' \
  --region <REGION> --profile <PROFILE>
```

CloudFormation owns the runtime, so the next stack update resets such a change. Prefer the stack parameters.

### Common patterns

| Use case | Idle timeout | Max lifetime |
|----------|--------------|--------------|
| Interactive coding | 15 min (default) | 4–8 hours |
| Long refactors / migrations | 30 min | 8 hours (max) |
| Quick one-shot tasks | 5 min | 30 min |
| Cost-conscious dev/test | 2–5 min | 15–30 min |

### Notes

- The idle timer resets every time you invoke or interact with the session.
- `maxLifetime` never resets — it's a hard cap from when the microVM was created.
- `idleRuntimeSessionTimeout` must be ≤ `maxLifetime`.
- Filesystem data (session storage, S3 Files, EFS) persists for 14 days of inactivity regardless of these timeouts.

Reference: [AgentCore Lifecycle Settings docs](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-lifecycle-settings.html)

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `kr onboard` says the name belongs to another person | Two logins reduced to the same short name. Pick another with `--name`; use `--takeover` only if the stack is really yours (for example your login name changed). |
| `kr` says a stack is `*_IN_PROGRESS` or `*_FAILED` | Wait for the running change. For `ROLLBACK_FAILED`, `DELETE_FAILED` or `UPDATE_ROLLBACK_FAILED`, continue the rollback or delete the stack in the CloudFormation console, then run the command again. |
| `kr admin deploy-base` fails again after a failed first deploy | kr removes the leftover bucket when it is empty. If it holds data, kr stops and tells you; empty or rename the bucket, then retry. |
| `kr offboard` ends with "incomplete" | The failed steps are listed above that line. Fix the cause (usually permissions) and run `kr offboard` again; your local settings were kept for that. |
| `kr doctor` warns "Runtime logs are kept forever" | Run `kr upgrade`; it sets 30-day retention on the runtime log group. |
| `exec format error` during build | `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes` |
| `Your AWS login has expired` / `Token has expired` | `aws sso login --profile <PROFILE>`. |
| `kr exec "..."` gets the command wrong on Windows | Windows PowerShell 5.1 mangles double quotes inside an argument to a native program. Use single quotes inside the command (`kr exec "echo 'a b'"`), or use PowerShell 7 or `cmd`. |
| Job shows "stopped" | The session ended (`maxLifetime`, or the microVM was replaced) before the job finished. Read its log with `kr logs`, then start a new task that continues on the same branch. |
