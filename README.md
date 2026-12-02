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

The following architecture diagram illustrates the AWS components used to deliver the solution. For an in-depth explanation of every component, see the [Architecture Deep Dive](docs/architecture-deep-dive.md).

![Architecture Diagram](./docs/media/architecture.png)

> Editable source: [`docs/media/architecture.drawio`](docs/media/architecture.drawio)

## Deployment Guide

See [docs/deployment-guide.md](docs/deployment-guide.md). A lead runs `kr admin deploy-base` and `kr admin build-image` once per account; each developer then runs `kr onboard`.

## User Guide

See [docs/user-guide.md](docs/user-guide.md). Install with `uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"`, then use `kr exec`, `kr run`, `kr logs` and `kr stop` from inside a git repository.

## Directories

```text
├── .github/                      # CI workflow (ruff, pytest, pip-audit, gitleaks) and Dependabot
├── infra.config.example          # Template for infra.config (legacy setup; the real file is git-ignored)
├── LICENSE                       # MIT
├── docs/                         # Guides
│   └── media/                    # Architecture and network diagrams (.drawio sources, .png exports)
├── infra/
│   └── cfn-vpc.yaml              # Legacy shared VPC + S3 Files stack
├── kiro/                         # The agent image and the legacy client (Python, shell)
│   ├── agent.config.example      # Template for agent.config (legacy setup; the real file is git-ignored)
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

Built by the UBC Cloud Innovation Centre (UBC CIC). Powered by AWS.

## License

Released under the [MIT License](LICENSE). Notable dependencies keep their own licenses: [boto3](https://github.com/boto/boto3) and [bedrock-agentcore](https://github.com/aws/bedrock-agentcore-sdk-python) (Apache-2.0), [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), and [Playwright CLI](https://github.com/microsoft/playwright-cli) (Apache-2.0). Kiro CLI is subject to the [Kiro terms](https://kiro.dev).