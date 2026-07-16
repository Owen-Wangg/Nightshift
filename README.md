# Kiro on AgentCore — Deployment Guide

Deploy Kiro as a headless coding agent on Amazon Bedrock AgentCore. Run long coding tasks in the cloud without keeping your laptop open.

## Architecture

```
Your machine                          AWS Cloud (<YOUR_REGION>)
─────────────                         ────────────────────────
connect.py ──WebSocket PTY──►  AgentCore Runtime (microVM)
                                    │
                                    ├─ Fetches KIRO_API_KEY from Token Vault
                                    ├─ Fetches GITHUB_PAT from Token Vault
                                    ├─ Configures git credentials
                                    └─ Runs kiro-cli headless
```

## Prerequisites

- AWS CLI configured with an SSO profile
- Docker Desktop with buildx (for arm64 images)
- Python 3 with `bedrock-agentcore` package
- WSL2 (for interactive sessions)
- A Kiro API key (from https://app.kiro.dev — admin must enable API key generation)
- A GitHub PAT (fine-grained, scoped to your repos)

## Quick Start (Already Deployed)

### One-shot command (PowerShell)

```powershell
$env:AWS_PROFILE = "<YOUR_PROFILE>"
$env:AWS_REGION = "<YOUR_REGION>"
python connect_win.py --prompt "Clone https://github.com/<YOUR_GITHUB_USER>/my-repo and fix issue #3, push to branch agent/fix-issue-3"
```

### Interactive session (WSL)

```bash
wsl
export AWS_PROFILE=<YOUR_PROFILE>
export AWS_REGION=<YOUR_REGION>
export PATH=$HOME/.local/bin:$PATH
python3 connect.py
```

### Resume a session

```bash
python3 connect.py --session <session-id>
```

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
> Then open each file under `kiro/steering/` and edit the placeholders (repo URL, project context, coding standards) to match your project — don't leave the example's content as-is. See [Customize the steering file](#3-customize-the-steering-file-for-your-project) below for details.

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

Save the stack outputs to `infra.config`.

### 3. Store secrets in Token Vault

```powershell
# Create workload identity
aws bedrock-agentcore-control create-workload-identity --name "kiro-coding-agent" --region <REGION> --profile <PROFILE>

# Store Kiro API key
aws bedrock-agentcore-control create-api-key-credential-provider --name "kiro-api-key" --api-key <YOUR_KIRO_KEY> --region <REGION> --profile <PROFILE>

# Store GitHub PAT
aws bedrock-agentcore-control create-api-key-credential-provider --name "github-pat" --api-key <YOUR_GITHUB_PAT> --region <REGION> --profile <PROFILE>
```

### 4. Build and push Docker image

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
$env:GATEWAY_URL = "https://placeholder-no-gateway"
python deploy.py
```

### 6. Connect

```bash
# WSL interactive
python3 connect.py

# PowerShell one-shot
python connect_win.py --prompt "Your task here"
```

## Updating the Image

After modifying `Dockerfile`, `run.sh`, or `steering/agent.md`:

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

No redeploy needed — keys are fetched fresh each session.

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

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Opens PRs for human review, never merges

## Giving the Agent Context (Repos, Instructions, README)

When you send a prompt to the agent, it starts with nothing but a blank workspace and the steering file baked into the image. To make it productive, you need to tell it what to work on. There are three layers to this.

### 1. Include the repo in the prompt

The simplest approach — tell the agent which repo to clone and what to do:

```powershell
python connect_win.py --prompt "Clone https://github.com/<USER>/my-app, read issue #5, fix it, and open a PR"
```

The agent will clone, read the project's own README/docs, and use that to understand the codebase. This works well when the target repo already has good documentation.

### 2. Pre-clone repos onto shared storage (S3 Files)

For repos the agent works on repeatedly, pre-clone them to `/mnt/s3files` so every session starts with the code already present:

```bash
# From inside a session (or via --cmd)
cd /mnt/s3files
git clone https://github.com/<USER>/my-app.git
```

Then your prompts can skip the clone step:

```powershell
python connect_win.py --prompt "In /mnt/s3files/my-app, read issue #5, fix it, push to branch agent/fix-issue-5"
```

Since S3 Files persists across sessions, the repo (and `node_modules`, build caches, etc.) will still be there next time.

### 3. Customize the steering file for your project

The steering file at `kiro/steering/agent.md` is the agent's permanent instruction set. Edit it to include project-specific context the agent should always know.

> **Before you start writing your own steering files:** copy over the example steering docs first, then edit them — don't write `agent.md` from scratch. See [CIC Kiro project steering docs](https://github.com/UBC-CIC/CIC-Kiro-project-structure/tree/main/.kiro/steering) for a working example, or use the copy commands in [First-Time Setup](#first-time-setup) above. After copying and editing, remember to rebuild and push the image (step 4 in [Updating the Image](#updating-the-image)) so the changes take effect.

**Add repo defaults:**

```markdown
## Default Repository

- Repo: https://github.com/<USER>/my-app
- Always `cd /mnt/s3files/my-app` and `git pull` before starting work.
- Default branch: `main`
```

**Add project architecture and conventions:**

```markdown
## Project Context

- This is a Next.js app with a Python FastAPI backend in `backend/`.
- Frontend tests: `npm test` from the root.
- Backend tests: `cd backend && pytest`.
- Always run both test suites before committing.

## Coding Standards

- Use TypeScript strict mode for frontend changes.
- Backend follows PEP 8; format with `black`.
- Never add new dependencies without checking if an existing one covers the use case.
```

**Add README-style instructions the agent should follow:**

```markdown
## How to Work on This Project

1. Pull latest from `main`.
2. Create branch `agent/<description>`.
3. Read the issue carefully — check linked issues and comments.
4. If the issue references a specific file, read that file first.
5. Run the linter (`npm run lint`) before committing.
6. Include the issue number in the commit message.
7. Open a PR with a summary of what was changed and why.
```

After editing the steering file, rebuild and push the image:

```powershell
docker buildx build --platform linux/arm64 -t "<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/coding-agents-kiro:latest" -f kiro/Dockerfile kiro --push
python deploy.py
```

### 4. Use multiple steering files for multi-repo setups

If the agent works across several projects, add more steering files:

```
kiro/steering/
├── agent.md              # Global rules (branch policy, restrictions)
├── my-app.md             # Project-specific context for my-app
└── infrastructure.md     # Rules for infra/CDK changes
```

Update the Dockerfile to copy them all:

```dockerfile
COPY --chown=agent:agent steering/ /home/agent/.kiro/steering/
```

Kiro reads all `.md` files in the steering directory, so each file adds to the agent's knowledge without replacing the others.

### 5. Pass context at invocation time (no rebuild needed)

For one-off context that doesn't belong in the image, include it directly in the prompt:

```powershell
python connect_win.py --prompt @"
Repository: /mnt/s3files/my-app
Branch from: main

Context: We just migrated from Express to Fastify. The old routes in src/routes/ 
need their handler signatures updated. See MIGRATION.md in the repo root for the 
pattern to follow.

Task: Update all route handlers in src/routes/ to use the Fastify pattern. 
Run tests. Commit and push to branch agent/fastify-migration.
"@
```

### Summary

| Method | When to use | Requires rebuild? |
|--------|-------------|-------------------|
| Repo in prompt | Ad-hoc tasks, different repos each time | No |
| Pre-cloned on S3 Files | Frequently used repos, fast start | No |
| Steering file | Permanent project rules and context | Yes |
| Multiple steering files | Multi-project agent | Yes |
| Inline prompt context | One-off instructions, experiment | No |

## File Structure

```
kiro/
├── Dockerfile          # Container image (Amazon Linux + kiro-cli)
├── run.sh              # Entrypoint: fetches secrets, launches kiro-cli
├── deploy.py           # Creates/updates AgentCore runtime
├── connect.py          # Interactive PTY connection (Linux/WSL)
├── connect_win.py      # Windows-compatible connection (--cmd/--prompt only)
├── cleanup.py          # Teardown runtime + IAM role
├── healthcheck.py      # Health endpoint for AgentCore
├── steering/agent.md   # Agent instructions and restrictions
├── agent.config        # ECR image URI
└── runtime_config.json # Runtime ID and ARN (created by deploy.py)
```

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `exec format error` during build | `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes` |
| `Token has expired` | `aws sso login --profile <PROFILE>` |
| Commits show "AgentCore Bot" | Start a new session (not `--session` to old one) |
| `termios` error on Windows | Use `connect_win.py` or WSL |
| VPC limit reached | Delete unused VPCs or request limit increase |

## Teardown

```powershell
python cleanup.py
aws cloudformation delete-stack --stack-name coding-agents-infra --region <REGION> --profile <PROFILE>
aws s3 rb s3://coding-agents-<ACCOUNT_ID>-<REGION> --force --profile <PROFILE>
```
