# Kiro on AgentCore

Run Kiro tasks, test suites and builds on Amazon Bedrock AgentCore instead of your laptop. Each developer gets their own cloud machine (a microVM with up to 8 vCPU and 32 GB) that keeps working when the laptop is closed. It is for teams that want Kiro to work on GitHub repositories, or want slow builds and tests off their own machines, without sharing keys.

There are two ways to use this repository:

- **`kr` (recommended):** an installable command-line tool. Every developer gets their own runtime and keys, and nobody needs Docker, Node.js or CDK on their laptop.
- **Legacy setup:** one shared runtime driven by `kiro/connect_win.py` and `kiro/deploy.py`. It keeps working but is not safe to share between developers.

| Index | Description |
| :---- | :---------- |
| [High-Level Architecture](#high-level-architecture) | How kr, the runtime, storage and keys fit together |
| [Deployment Guide](#deployment-guide) | Account setup for leads, developer onboarding, cleanup |
| [User Guide](#user-guide) | Everyday `kr` commands |
| [Directories](#directories) | Repository layout |
| [Security](#security) | What is enforced and what is only recommended |
| [Modification Guide](#modification-guide) | Change the agent's behavior and steering |
| [Dependency Management](#dependency-management) | Lock files and pinned versions |
| [Changelog](#changelog) | Release history |
| [Credits](#credits) | The team |
| [License](#license) | License details |

## High-Level Architecture

```mermaid
flowchart LR
  subgraph laptop[Your laptop]
    kr[kr CLI]
  end
  subgraph aws[AWS account, one Region]
    s3[(S3 bucket)]
    s3f[S3 Files file system<br/>mounted at /mnt/s3files<br/>one access point per developer]
    subgraph vpc[VPC, private subnets, one shared NAT gateway]
      rt[AgentCore runtime<br/>one microVM per session]
    end
    tv[Token Vault<br/>Kiro key, GitHub token]
    ecr[ECR agent image]
    cb[CodeBuild]
  end
  gh[GitHub]
  kr -- "runtime shell (WebSocket)" --> rt
  kr -- "exec bundles, fetched files<br/>(exchange/)" --> s3
  rt -- "bundles, fetch archives" --> s3
  rt -- "job logs, saved files" --> s3f --> s3
  rt -- "keys on demand" --> tv
  rt -- "fork pushes, upstream fetches" --> gh
  cb --> ecr --> rt
```

For a walkthrough of every component, see the [Architecture Deep Dive](docs/architecture-deep-dive.md).

> **Note:** this Mermaid diagram stands in for a draw.io diagram with the official AWS icons. The editable source (`docs/media/architecture.drawio`) is still to be added.

## Deployment Guide

See [docs/deployment-guide.md](docs/deployment-guide.md). A lead runs `kr admin deploy-base` and `kr admin build-image` once per account; each developer then runs `kr onboard`.

## User Guide

See [docs/user-guide.md](docs/user-guide.md). Install with `uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"`, then use `kr exec`, `kr run`, `kr logs` and `kr stop` from inside a git repository.

## Directories

```text
├── docs/                         # Guides
├── infra/
│   └── cfn-vpc.yaml              # Legacy shared VPC + S3 Files stack
├── kiro/                         # The agent image and the legacy client (Python, shell)
│   ├── Dockerfile                # Amazon Linux image: Node, uv, kiro-cli, Playwright CLI, tmux
│   ├── kr-remote                 # Job runner inside the microVM, driven by kr (Python 3.9)
│   ├── run.sh                    # Starts kiro-cli with the Kiro key from Token Vault
│   ├── job.sh                    # Legacy detached jobs in tmux
│   ├── healthcheck.py            # /ping endpoint (HealthyBusy while a job runs)
│   ├── git-credential-tokenvault # git credential helper: GitHub token from Token Vault on demand
│   ├── steering/                 # agent.md and project.example.md (plus organization standards)
│   ├── deploy.py, connect.py, connect_win.py, cleanup.py   # Legacy runtime deploy and clients
│   └── setup-secrets.ps1, build-and-deploy.ps1             # Legacy key and image scripts
└── kr/                           # The kr CLI (Python 3.10+, uv)
    ├── src/kiro_remote/          # cli, commands, remote (runtime shell), gitlocal, config, provisioning, doctor, console
    │   └── templates/            # base.yaml (shared stack) and developer.yaml (per-developer stack)
    └── tests/                    # pytest: client, provisioning and templates, runtime scripts
```

- `/kr`: the command-line client and its CloudFormation templates (Python)
- `/kiro`: what runs on AgentCore: the image, job runner, health check and steering (Python, shell)
- `/infra`: CloudFormation for the legacy setup
- `/docs`: project documentation

## API Documentation

Not applicable: this project exposes no HTTP API of its own. `kr` talks to AWS APIs and the AgentCore runtime shell.

## Security

See [docs/security-guide.md](docs/security-guide.md).

## Modification Guide

See [docs/modification-guide.md](docs/modification-guide.md) for steering files, project context and agent rules.

## Dependency Management

See [docs/dependency-management.md](docs/dependency-management.md).

## Changelog

See [docs/changelog.md](docs/changelog.md).

## Credits

Built by the UBC Cloud Innovation Centre (UBC CIC). The `kr` client was written by Contributor. Powered by AWS.

## License

No `LICENSE` file is committed yet. The CIC default is MIT; add the file before the repository is made public. Notable dependencies keep their own licenses: [boto3](https://github.com/boto/boto3) and [bedrock-agentcore](https://github.com/aws/bedrock-agentcore-sdk-python) (Apache-2.0), [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), and [Playwright CLI](https://github.com/microsoft/playwright-cli) (Apache-2.0). Kiro CLI is subject to the [Kiro terms](https://kiro.dev).