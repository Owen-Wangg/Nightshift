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

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Opens PRs for human review, never merges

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
