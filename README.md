# Kiro on AgentCore — Deployment Guide

Deploy Kiro as a headless coding agent on Amazon Bedrock AgentCore. Run long coding tasks in the cloud without keeping your laptop open.

## Architecture

```
Your machine                          AWS Cloud (<YOUR_REGION>)
─────────────                         ────────────────────────
connect.py ──WebSocket PTY──►  AgentCore Runtime (microVM)
                                    │
                                    ├─ Fetches KIRO_API_KEY from Token Vault
                                    ├─ git fetches GITHUB_PAT from Token Vault on demand
                                    │  (credential helper, never written to disk)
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

### Run a task (PowerShell)

```powershell
$env:AWS_PROFILE = "<YOUR_PROFILE>"
$env:AWS_REGION = "<YOUR_REGION>"
python connect_win.py --prompt "Clone https://github.com/<YOUR_GITHUB_USER>/my-repo and fix issue #3, push to branch agent/fix-issue-3"
```

Every prompt runs as a **job** inside tmux on the microVM. The client follows its output, but closing the window, pressing Ctrl+C or losing the network does not stop the task. While a job runs, the health check reports `HealthyBusy`, so the session outlives the idle timeout, up to `maxLifetime` (8 hours by default). Job files (prompt, output log, exit code) are kept in `/mnt/s3files/jobs/<session-id>/`.

| Command | What it does |
|---------|--------------|
| `--prompt "..."` | Start a job and follow its output |
| `--prompt "..." --bg` | Start a job and return immediately |
| `--session <id> --logs` | Follow a running job's output, or print it if the job has finished |
| `--status` | List recent jobs with their state (running, finished, stopped) |
| `--session <id> --resume --prompt "..."` | Follow-up in the same conversation |
| `--session <id> --stop` | End the session's microVM now instead of waiting for the idle timeout. Job logs and pushed branches are kept. |
| `--interactive [--session <id>]` | Live `kiro-cli` in tmux. Detach with Ctrl+B then D, and reattach with the same `--session`. Needs Windows Terminal or a PowerShell console window. |
| `--cmd "..."` | Run a raw shell command |

`--resume` works while that session's microVM is still running. After the session ends, start a new prompt that names the branch to continue on. Run one job at a time per repository checkout, because jobs share `/mnt/s3files`.

### Interactive session (WSL)

```bash
wsl
export AWS_PROFILE=<YOUR_PROFILE>
export AWS_REGION=<YOUR_REGION>
export PATH=$HOME/.local/bin:$PATH
python3 connect.py
```

### Resume a session (WSL)

```bash
python3 connect.py --session <session-id>
```

### Browser testing

The image includes [Playwright CLI](https://github.com/microsoft/playwright-cli) and Chromium, so the agent can open a running app, click through flows and take screenshots. Google Chrome has no Linux arm64 build, so pass `--browser=chromium` to `playwright-cli open`. The steering file already tells the agent to.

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

Or, from the repo root, run `kiro/setup-secrets.ps1`. It prompts for both keys with hidden input, so they don't end up in your shell history, and updates them if they already exist:

```powershell
$env:AWS_PROFILE = "<PROFILE>"; .\kiro\setup-secrets.ps1 -Region <REGION>
```

Scope the GitHub PAT to the repositories the agent works on. If you can't create tokens for the upstream organization, use a fine-grained PAT on your own fork (Contents and Pull requests: read and write) and fill in `kiro/steering/project.md` as described in [Agent Behavior](#agent-behavior).

### 4. Build and push Docker image

**Recommended: build on CodeBuild.** `kiro/build-and-deploy.ps1` packages `kiro/`, builds the arm64 image on an arm64 CodeBuild machine, pushes it to ECR and runs `deploy.py`. Nothing is compiled locally, and there's no QEMU emulation. The first run creates the CodeBuild project and a scoped IAM role. Create the ECR repository and fill in `kiro/agent.config` (`ECR_REPO`, `ECR_URI`) first.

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

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Works fork-based: fetches from the upstream repo, pushes branches to your fork, and prints a compare link so you can open the PR yourself. It never merges.

`agent.md` uses the placeholders `<FORK_OWNER>` and `<UPSTREAM_OWNER>`. Fill them in, plus your default repository and its build and test commands, in `kiro/steering/project.md`:

```bash
cp kiro/steering/project.example.md kiro/steering/project.md
# edit project.md, then rebuild the image and run deploy.py
```

`project.md` is git-ignored so your personal settings stay out of the repo, but every file in `kiro/steering/` is copied into the image. The same applies to organization standards you copy in (for example `ubc-cic-*.md`).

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
├── Dockerfile                # Container image (Amazon Linux, Node, kiro-cli, Playwright CLI, tmux)
├── run.sh                    # Launcher: fetches the Kiro key, starts kiro-cli
├── job.sh                    # Detached jobs in tmux (start, logs, status)
├── git-credential-tokenvault # git credential helper: GitHub PAT from Token Vault on demand
├── deploy.py                 # Creates/updates AgentCore runtime and its IAM role
├── connect.py                # Interactive PTY connection (Linux/WSL)
├── connect_win.py            # Windows client (jobs, logs, status, resume, interactive)
├── cleanup.py                # Teardown: runtime, IAM role, Token Vault keys
├── healthcheck.py            # /ping endpoint (HealthyBusy while a job runs)
├── setup-secrets.ps1         # Store or rotate the Kiro and GitHub keys
├── build-and-deploy.ps1      # Build the image on CodeBuild, push to ECR, run deploy.py
├── steering/                 # agent.md, project.example.md (+ git-ignored project.md)
├── agent.config              # ECR image URI
└── runtime_config.json       # Runtime ID and ARN (created by deploy.py)
```

## Troubleshooting

| Issue | Fix |
|-------|-----|
| `exec format error` during build | `docker run --rm --privileged multiarch/qemu-user-static --reset -p yes` |
| `Your AWS login has expired` / `Token has expired` | `aws sso login --profile <PROFILE>`. `connect_win.py` prints the command with your profile filled in. |
| Commits show "AgentCore Bot" | Start a new session (not `--session` to old one) |
| `termios` error on Windows | Use `connect_win.py` or WSL |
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
