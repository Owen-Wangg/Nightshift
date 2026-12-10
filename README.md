# Kiro on AgentCore

Run Kiro tasks, test suites and builds on Amazon Bedrock AgentCore instead of your laptop. Each developer gets their own cloud machine (a microVM with up to 8 vCPU and 32 GB) that keeps working when the laptop is closed. It is for teams that want Kiro to work on GitHub repositories, or want slow builds and tests off their own machines, without sharing keys.

You use this repository through `kr`, an installable command-line tool. Every developer gets their own runtime and keys, and nobody needs Docker, Node.js or CDK on their laptop.

| Index | Description |
| :---- | :---------- |
| [First 15 minutes](#first-15-minutes) | Install, onboard and run a first job |
| [High-Level Architecture](#high-level-architecture) | How kr, the runtime, storage and keys fit together |
| [Deployment Guide](#deployment-guide) | Account setup for leads, developer onboarding, cleanup |
| [User Guide](#user-guide) | Everyday `kr` commands |
| [Directories](#directories) | Repository layout |
| [Troubleshooting](#troubleshooting) | Fixes keyed by `kr doctor` output |
| [Security](#security) | What is enforced and what is only recommended, and the incident runbook |
| [Modification Guide](#modification-guide) | Change the agent's behavior and steering |
| [Dependency Management](#dependency-management) | Lock files and pinned versions |
| [Contributing](#contributing) | Set up, test and submit changes |
| [Changelog](#changelog) | Release history |
| [Credits](#credits) | The team |
| [License](#license) | License details |

## First 15 minutes

For a developer whose lead has already set up the account:

```bash
uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"   # from a fork: use the fork's owner
aws sso login --profile <PROFILE>
kr onboard --profile <PROFILE> --region <REGION>   # asks for a Kiro API key and a GitHub token
cd path/to/your-git-repo                           # kr exec and kr run work from inside a git repository
kr exec "echo hi"                                  # runs on your local files, no Kiro credits
kr run "Explain what this repository does"         # sees only what is pushed to GitHub; code changes end as an agent/* branch
kr stop                                            # end the session so it stops billing
```

Run `kr doctor` if anything fails. The [User Guide](docs/user-guide.md#first-15-minutes) explains each step.

## High-Level Architecture

The following architecture diagram illustrates the AWS components used to deliver the solution. For an in-depth explanation of every component, see the [Architecture Deep Dive](docs/architecture-deep-dive.md). The numbered badges in the diagram match the numbered steps of its walkthrough. Optional components (AWS Budgets, Amazon SNS and the CloudWatch activity alarm) exist only when `kr onboard --monthly-budget` is used.

![Architecture Diagram](./docs/media/architecture.png)

> Editable source: [`docs/media/architecture.drawio`](docs/media/architecture.drawio)

## Deployment Guide

See [docs/deployment-guide.md](docs/deployment-guide.md), including its [cost expectations](docs/deployment-guide.md#cost-expectations). A lead runs `kr admin deploy-base` and `kr admin build-image` once per account; each developer then runs `kr onboard`.

## User Guide

See [docs/user-guide.md](docs/user-guide.md). Install with `uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"`, then use `kr exec`, `kr run`, `kr logs` and `kr stop` from inside a git repository. (If you install from a fork, replace `UBC-CIC` with the fork's owner, or you get the upstream code.) `kr status --json` and `kr sessions --json` print a JSON array on stdout for scripts. `kr office` opens a read-only local page that shows your recent jobs as characters in a pixel-art office. `kr merge` merges many `agent/*` branches into one tested integration branch with a script, no AI ([docs/merge.md](docs/merge.md)). Out of Kiro credits? `kr engine claude` (or `kr run --engine claude`) runs jobs with Claude Code on Amazon Bedrock instead, using the runtime's IAM role; see the [user guide](docs/user-guide.md#switching-to-claude-when-kiro-credits-run-out) and the [data residency table](docs/security-guide.md#claude-engine-data-residency-iam-and-guard). The guide also lists what works on AgentCore and its limits.

## Directories

```text
├── .github/                      # CI workflow (ruff, pytest, pip-audit, cfn-lint, Checkov, Bandit, Semgrep, gitleaks, image build and scan), version-drift check and Dependabot
├── CONTRIBUTING.md               # How to set up, test and submit changes
├── LICENSE                       # MIT
├── docs/                         # Guides
│   ├── media/                    # Architecture and network diagrams (.drawio sources, .png exports)
│   └── research/                 # Background notes on agent workflows and the guard
├── kiro/                         # The agent image (Python, shell)
│   ├── Dockerfile                # Amazon Linux image: Node, AWS CLI, CDK, uv, kiro-cli, Playwright CLI, tmux
│   ├── kr-remote                 # Job runner inside the microVM, driven by kr (Python 3.9)
│   ├── run.sh                    # Starts kiro-cli with the Kiro key from Token Vault
│   ├── healthcheck.py            # /ping endpoint (HealthyBusy while a job runs)
│   ├── git-credential-tokenvault # git credential helper: GitHub token from Token Vault on demand
│   ├── .hadolint.yaml            # Hadolint rules the image build ignores on purpose
│   ├── ruff.toml                 # Lint settings for the Python 3.9 files in kiro/
│   ├── guard/                    # kr-guard agent, hook (guard.py, run-guard.sh) and test-guard.sh
│   ├── steering/                 # agent.md, agent-tools.md and project.example.md (plus organization standards)
└── kr/                           # The kr CLI (Python 3.10+, uv)
    ├── src/kiro_remote/          # cli, commands, remote (runtime shell), sessions, aws, gitlocal, config, provisioning, doctor, console, extras, output, flow, merge, merge_remote, ship, wait, shard, pool, office
    │   └── templates/            # base.yaml (shared stack) and developer.yaml (per-developer stack)
    └── tests/                    # pytest: client, provisioning and templates, runtime scripts
```

- `/kr`: the command-line client and its CloudFormation templates (Python)
- `/kiro`: what runs on AgentCore: the image, job runner, health check and steering (Python, shell)
- `/docs`: project documentation

## API Documentation

Not applicable: this project exposes no HTTP API of its own. `kr` talks to AWS APIs and the AgentCore runtime shell.

## Troubleshooting

See [docs/troubleshooting.md](docs/troubleshooting.md). Start with `kr doctor`.

## Security

See [docs/security-guide.md](docs/security-guide.md). Its [incident runbook](docs/security-guide.md#incident-runbook) covers revoking keys, rotating Token Vault secrets, stopping runtimes and offboarding.

## Modification Guide

See [docs/modification-guide.md](docs/modification-guide.md) for steering files, project context and agent rules.

## Dependency Management

See [docs/dependency-management.md](docs/dependency-management.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Changelog

See [docs/changelog.md](docs/changelog.md).

## Credits

Built by the UBC Cloud Innovation Centre (UBC CIC). Powered by AWS.

## License

Released under the [MIT License](LICENSE). Notable dependencies keep their own licenses: [boto3](https://github.com/boto/boto3) and [bedrock-agentcore](https://github.com/aws/bedrock-agentcore-sdk-python) (Apache-2.0), [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), and [Playwright CLI](https://github.com/microsoft/playwright-cli) (Apache-2.0). Kiro CLI is subject to the [Kiro terms](https://kiro.dev).