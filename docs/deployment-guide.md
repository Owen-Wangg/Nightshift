# Deployment Guide

## Table of contents

- [kr: setting up an account (leads)](#kr-setting-up-an-account-leads)
- [Legacy setup: one shared runtime](#legacy-setup-one-shared-runtime)
- [Session lifecycle](#session-lifecycle-idle-timeout--max-duration)
- [Troubleshooting](#troubleshooting)
- [Teardown (legacy setup)](#teardown)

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

## Legacy setup: one shared runtime


The sections below describe the original setup: one runtime and one set of keys, driven by `kiro/connect_win.py` and `kiro/deploy.py`. It keeps working, but it isn't safe to share between developers. New setups should use `kr`.

### Prerequisites (legacy setup)

- AWS CLI configured with an SSO profile
- Docker Desktop with buildx (for arm64 images)
- Python 3 with `bedrock-agentcore` package
- WSL2 (for interactive sessions)
- A Kiro API key (from https://app.kiro.dev — admin must enable API key generation)
- A GitHub PAT (fine-grained, scoped to your repos)

## First-Time Setup

> **Copy the steering docs first.** Before you build the image, make sure `kiro/steering/` contains the project's steering docs (not just the default `agent.md`). Use the [CIC Kiro project steering docs](https://github.com/UBC-CIC/CIC-Kiro-project-structure/tree/main/.kiro/steering) as a reference example:
>
> ```bash
> # Clone the example repo somewhere temporary
> git clone https://github.com/UBC-CIC/CIC-Kiro-project-structure.git /tmp/cic-kiro-example
>
> # Copy its steering docs into this project
> cp -r /tmp/cic-kiro-example/.kiro/steering/. kiro/steering/
>
> # Clean up the temp clone
> rm -rf /tmp/cic-kiro-example
> ```
>
> Then open each file under `kiro/steering/` and edit the placeholders (repo URL, project context, coding standards) to match your project — don't leave the example's content as-is. See [Customize the steering file](modification-guide.md#3-customize-the-steering-file-for-your-project) below for details.

### 1. Install Python dependency

```bash
pip install bedrock-agentcore
```

### 2. Deploy shared infrastructure

```powershell
# Create S3 bucket
aws s3api create-bucket --bucket coding-agents-<ACCOUNT_ID>-<REGION> --region <REGION> --create-bucket-configuration LocationConstraint=<REGION> --profile <PROFILE>

# Deploy CloudFormation (VPC + S3 Files)
aws cloudformation deploy --template-file infra/cfn-vpc.yaml --stack-name coding-agents-infra --region <REGION> --parameter-overrides BucketName=coding-agents-<ACCOUNT_ID>-<REGION> --capabilities CAPABILITY_NAMED_IAM --profile <PROFILE>
```

Copy `infra.config.example` to `infra.config` (git-ignored) and save the stack outputs there.

### 3. Store secrets in Token Vault

```powershell
# Create workload identity
aws bedrock-agentcore-control create-workload-identity --name "kiro-coding-agent" --region <REGION> --profile <PROFILE>

# Store Kiro API key
aws bedrock-agentcore-control create-api-key-credential-provider --name "kiro-api-key" --api-key <YOUR_KIRO_KEY> --region <REGION> --profile <PROFILE>

# Store GitHub PAT
aws bedrock-agentcore-control create-api-key-credential-provider --name "github-pat" --api-key <YOUR_GITHUB_PAT> --region <REGION> --profile <PROFILE>
```

Or, from the repo root, run `kiro/setup-secrets.ps1`. It prompts for both keys with hidden input, so they don't end up in your shell history, and updates them if they already exist:

```powershell
$env:AWS_PROFILE = "<PROFILE>"; .\kiro\setup-secrets.ps1 -Region <REGION>
```

Scope the GitHub PAT to the repositories the agent works on. If you can't create tokens for the upstream organization, use a fine-grained PAT on your own fork (Contents and Pull requests: read and write) and fill in `kiro/steering/project.md` as described in [Agent Behavior](modification-guide.md#agent-behavior).

### 4. Build and push Docker image

**Recommended: build on CodeBuild.** `kiro/build-and-deploy.ps1` packages `kiro/`, builds the arm64 image on an arm64 CodeBuild machine, pushes it to ECR and runs `deploy.py`. Nothing is compiled locally, and there's no QEMU emulation. The first run creates the CodeBuild project and a scoped IAM role. Create the ECR repository, copy `kiro/agent.config.example` to `kiro/agent.config` (git-ignored) and fill it in (`ECR_REPO`, `ECR_URI`) first.

```powershell
aws ecr create-repository --repository-name coding-agents-kiro --image-scanning-configuration scanOnPush=true --region <REGION> --profile <PROFILE>
$env:AWS_PROFILE = "<PROFILE>"
.\kiro\build-and-deploy.ps1 -SkipDeploy   # first time: deploy in step 5 after the secrets exist
```

**Alternative: build locally with Docker Desktop:**

```powershell
# Create ECR repo
aws ecr create-repository --repository-name coding-agents-kiro --region <REGION> --profile <PROFILE>

# Login to ECR
aws ecr get-login-password --region <REGION> --profile <PROFILE> | docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com

# Register QEMU for arm64 cross-compilation
docker run --rm --privileged multiarch/qemu-user-static --reset -p yes

# Build and push
docker buildx build --platform linux/arm64 -t "<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/coding-agents-kiro:latest" -f kiro/Dockerfile kiro --push
```

### 5. Deploy runtime

```powershell
$env:AWS_PROFILE = "<PROFILE>"
python deploy.py
```

Optional settings (environment variables, or lines in `infra.config`):

| Setting | Default | Description |
|---------|---------|-------------|
| `GATEWAY_URL` | none | AgentCore Gateway URL for MCP tools. Leave unset if you don't use a gateway. |
| `GITHUB_USERNAME` | `agent` | GitHub user that the git credential helper sends with the token |
| `RUNTIME_MEMORY_MIB` | `8192` | Platform V2 resource configuration: `1024`, `2048`, `4096` or `8192` (2 vCPU / 8 GB baseline, bursting to 8 vCPU / 32 GB). `0` uses default consumption pricing (2 vCPU / 8 GB). See [Resource configurations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-how-it-works.html#runtime-v2-resource-configurations). |

### 6. Connect

```bash
# WSL interactive
python3 connect.py

# PowerShell one-shot
python connect_win.py --prompt "Your task here"
```

## Updating the Image

After modifying `Dockerfile`, `run.sh`, or anything in `steering/` (including the git-ignored `project.md`):

```powershell
$env:AWS_PROFILE = "<PROFILE>"
.\kiro\build-and-deploy.ps1
```

Changes apply to new sessions only. Running sessions keep the image they started with.

With a local Docker build instead:

```powershell
# Re-register QEMU (if Docker Desktop was restarted)
docker run --rm --privileged multiarch/qemu-user-static --reset -p yes

# Rebuild and push (uses cached layers, fast)
docker buildx build --platform linux/arm64 -t "<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/coding-agents-kiro:latest" -f kiro/Dockerfile kiro --push

# Update runtime to pick up new image
python deploy.py
```

## Updating Secrets

```powershell
# Update Kiro API key
aws bedrock-agentcore-control update-api-key-credential-provider --name "kiro-api-key" --api-key <NEW_KEY> --region <REGION> --profile <PROFILE>

# Update GitHub PAT
aws bedrock-agentcore-control update-api-key-credential-provider --name "github-pat" --api-key <NEW_PAT> --region <REGION> --profile <PROFILE>
```

No redeploy needed: keys are fetched fresh each session. Or run `.\kiro\setup-secrets.ps1`, which prompts with hidden input.

Fine-grained GitHub tokens expire. Every task log shows the expiry date (`[github] GitHub token expires ...`) and warns when fewer than 14 days are left.

## Session Lifecycle (Idle Timeout & Max Duration)

Each session runs in its own microVM. Two timeouts control how long it stays alive:

| Setting | Default | Range | Description |
|---------|---------|-------|-------------|
| `idleRuntimeSessionTimeout` | 900s (15 min) | 60–28800s | Time a session can sit idle before the microVM shuts down |
| `maxLifetime` | 28800s (8 hours) | 60–28800s | Absolute max lifetime per microVM instance |

When either timeout fires, the microVM terminates but the filesystem persists. Resuming the same session ID provisions a fresh microVM with the same storage.

### Configure via environment variables

Set these before running `deploy.py`:

```powershell
# Example: 30-minute idle timeout, 4-hour max lifetime
$env:IDLE_TIMEOUT = "1800"
$env:MAX_LIFETIME = "14400"
python deploy.py
```

Or add them to `infra.config`:

```
IDLE_TIMEOUT=1800
MAX_LIFETIME=14400
```

### Change on an existing runtime (no redeploy needed)

```powershell
aws bedrock-agentcore-control update-agent-runtime `
  --agent-runtime-id <RUNTIME_ID> `
  --lifecycle-configuration '{\"idleRuntimeSessionTimeout\": 1800, \"maxLifetime\": 14400}' `
  --region <REGION> --profile <PROFILE>
```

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
| `Your AWS login has expired` / `Token has expired` | `aws sso login --profile <PROFILE>`. `connect_win.py` prints the command with your profile filled in. |
| Commits show "AgentCore Bot" | Start a new session (not `--session` to old one) |
| `termios` error on Windows | Use `connect_win.py` or WSL |
| `kr exec "..."` gets the command wrong on Windows | Windows PowerShell 5.1 mangles double quotes inside an argument to a native program. Use single quotes inside the command (`kr exec "echo 'a b'"`), or use PowerShell 7 or `cmd`. |
| `--interactive` says it needs a real console | Run it in Windows Terminal or a PowerShell window, not from an IDE output pane or a redirected shell |
| Job shows "stopped" | The session ended (`maxLifetime`, or the microVM was replaced) before the job finished. Read its log with `--session <id> --logs`, then start a new prompt that continues on the same branch. |
| VPC limit reached | Delete unused VPCs or request limit increase |

## Teardown

```powershell
python cleanup.py
aws cloudformation delete-stack --stack-name coding-agents-infra --region <REGION> --profile <PROFILE>
aws ecr delete-repository --repository-name coding-agents-kiro --force --region <REGION> --profile <PROFILE>
aws s3 rb s3://coding-agents-<ACCOUNT_ID>-<REGION> --force --profile <PROFILE>
```

`cleanup.py` deletes the runtime, its IAM role, the workload identity and both Token Vault keys. Use `--keep-identity` to keep the keys. If versioning is enabled on the bucket, `s3 rb --force` can't remove old object versions. Empty the bucket in the S3 console first, then run it.
