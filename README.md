# Nightshift

Nightshift runs coding agents (Claude Code by default) on their own cloud machine in your AWS account, so your laptop stays free and the work continues while you sleep. You hand a task to the agent with one command, close the lid, and come back to a pushed `agent/*` branch and a link for opening the pull request. The same machine also runs slow builds and test suites. It is built on Amazon Bedrock AgentCore: each developer gets a private microVM (2 vCPU and 8 GB by default, bursting up to 8 vCPU and 32 GB) with their own keys, so nothing is shared between developers. `ns office` opens a local pixel-art office where each of your jobs is a small character at work.

The command is `ns` (the longer alias `night` works too). The old name `kr` stays a working alias, so existing scripts keep running. The Python package is still `nightshift` and the repository is still named Kiro-AgentCore for now.

- **Claude Code on Amazon Bedrock** is the default engine. It uses the runtime's IAM role, so it needs no extra key. The usage is billed to your AWS account, and each job has a spend cap (`--max-usd`, default 20 USD). It reads the repository's `CLAUDE.md` and `AGENTS.md`; the repository's `.claude/` settings and MCP servers are ignored.
- **Kiro** (kiro-cli) is an optional second engine. It needs a Kiro Pro+ subscription and a Kiro API key. Both engines run with the same guard, branches, logs and `ns office`. Only Kiro reads the repository's `.kiro/` configuration, and `ns attach` (a live tmux session) is Kiro only; those parts stay documented in labelled Kiro sections.

You use Nightshift through `ns`, an installable command-line tool. Nobody needs Docker, Node.js or CDK on their laptop.

| Index | Description |
| :---- | :---------- |
| [First 15 minutes](#first-15-minutes) | Install, onboard and run a first job |
| [High-Level Architecture](#high-level-architecture) | How ns, the runtime, storage and keys fit together |
| [Deployment Guide](#deployment-guide) | Account setup for leads, developer onboarding, cleanup |
| [User Guide](#user-guide) | Everyday `ns` commands |
| [Directories](#directories) | Repository layout |
| [Troubleshooting](#troubleshooting) | Fixes keyed by `ns doctor` output |
| [Security](#security) | What is enforced and what is only recommended, and the incident runbook |
| [Modification Guide](#modification-guide) | Change the agent's behavior, and add your team's steering |
| [Dependency Management](#dependency-management) | Lock files and pinned versions |
| [Contributing](#contributing) | Set up, test and submit changes |
| [Changelog](#changelog) | Release history |
| [Credits](#credits) | The team |
| [License](#license) | License details |

## First 15 minutes

For a developer whose lead has already set up the account:

```bash
uv tool install "git+https://github.com/OWNER/Kiro-AgentCore#subdirectory=kr"   # OWNER: the owner of the repository you use, for example your fork
aws sso login --profile <PROFILE>
ns onboard --profile <PROFILE> --region <REGION>   # asks which engines you want (default: claude) and for a GitHub token
cd path/to/your-git-repo                           # ns exec and ns run work from inside a git repository
ns exec "echo hi"                                  # runs on your local files, no AI
ns run "Explain what this repository does"         # runs on Claude by default (--engine kiro for Kiro); sees only what is pushed to GitHub; code changes end as an agent/* branch
ns stop                                            # end the session so it stops billing
```

Before you start you need `uv`, `git` with read access to the repository, and the AWS CLI v2 for `aws sso login`. `ns ship` also needs `gh`. Supported Regions are `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1` and `ca-central-1`. Each engine needs:

- **Claude:** an AWS account where Anthropic models are enabled in Amazon Bedrock. By default ns calls Bedrock in `ca-central-1` through the `us.` cross-Region inference profiles for Sonnet, Haiku and Opus (the stack parameters `BedrockRegion` and `BedrockProfilePrefix` change this). `global.` profiles are denied.
- **Kiro:** a Kiro Pro+ subscription and a Kiro API key from [app.kiro.dev](https://app.kiro.dev).

Both need a GitHub fine-grained token. Run `ns doctor` if anything fails. The [User Guide](docs/user-guide.md#first-15-minutes) explains each step, and [Choosing an engine](docs/user-guide.md#choosing-an-engine) covers switching.

## High-Level Architecture

The following architecture diagram illustrates the AWS components used to deliver the solution. For an in-depth explanation of every component, see the [Architecture Deep Dive](docs/architecture-deep-dive.md). The numbered badges in the diagram match the numbered steps of its walkthrough. Optional components (two AWS Budgets budgets, Amazon SNS and two CloudWatch activity alarms) exist only when a monthly budget above 0 and an alert email are both set: `ns onboard` asks for them, or you pass `--monthly-budget` and `--budget-email`.

![Architecture Diagram](./docs/media/architecture.png)

> Editable source: [`docs/media/architecture.drawio`](docs/media/architecture.drawio)

## Deployment Guide

See [docs/deployment-guide.md](docs/deployment-guide.md), including its [cost expectations](docs/deployment-guide.md#cost-expectations). A lead runs `ns admin deploy-base` and `ns admin build-image` once per account; each developer then runs `ns onboard`.

## User Guide

See [docs/user-guide.md](docs/user-guide.md). Install with `uv tool install "git+https://github.com/OWNER/Kiro-AgentCore#subdirectory=kr"` (replace `OWNER` with the owner of the repository you use, or you get that repository's code), then use `ns exec`, `ns run`, `ns logs` and `ns stop` from inside a git repository. `ns engine kiro` or `ns run --engine kiro` runs jobs with Kiro instead of Claude; `KR_ENGINE` does the same from the environment. If an engine stops a job (no credits, throttling, no model access), ns prints the command that continues on the other engine. It never switches by itself. See [Choosing an engine](docs/user-guide.md#choosing-an-engine) and the [data residency table](docs/security-guide.md#claude-engine-data-residency-iam-and-guard). `ns status --json` and `ns sessions --json` print a JSON array on stdout for scripts. `ns office` opens a read-only local page that shows your recent jobs as characters in a pixel-art office. `ns merge` merges many `agent/*` branches into one tested integration branch with a script, no AI, and `ns ship` carries it through a PR (it needs `--test CMD` or `--no-test`) ([docs/merge.md](docs/merge.md)). `ns wait JOB... [--report]` blocks until jobs end by reading S3 (no microVM) and prints one row, or with `--report` a summary, per job; `ns fan prompts.txt --wait` starts jobs and waits the same way. `ns pool start N` keeps N warm sessions, and each claim of a pool session starts a background top-up of the pool (`KR_POOL_TOPUP=0` turns it off). The exit codes are in the [troubleshooting guide](docs/troubleshooting.md#ns-exit-codes). The guide also lists what works on AgentCore and its limits.

## Directories

```text
├── .github/                      # CI workflow (ruff, pytest, pip-audit, cfn-lint, Checkov, Bandit, Semgrep, gitleaks, image build and scan), version-drift check and Dependabot
├── CONTRIBUTING.md               # How to set up, test and submit changes
├── LICENSE                       # MIT
├── docs/                         # Guides
│   ├── media/                    # Architecture and network diagrams (.drawio sources, .png exports)
│   └── research/                 # Background notes on agent workflows and the guard
├── kiro/                         # The agent image (Python, shell)
│   ├── Dockerfile                # Amazon Linux image: Node, AWS CLI, CDK, uv, kiro-cli, Claude Code, Playwright CLI, tmux
│   ├── kr-remote                 # Job runner inside the microVM, driven by ns (Python 3.9)
│   ├── run.sh                    # Starts the chosen engine (Claude Code with the runtime role, or kiro-cli with the Kiro key from Token Vault)
│   ├── healthcheck.py            # /ping endpoint (HealthyBusy while a job runs)
│   ├── git-credential-tokenvault # git credential helper: GitHub token from Token Vault on demand
│   ├── .hadolint.yaml            # Hadolint rules the image build ignores on purpose
│   ├── ruff.toml                 # Lint settings for the Python 3.9 files in kiro/
│   ├── guard/                    # kr-guard agent, hook (guard.py, run-guard.sh) and test-guard.sh
│   ├── steering/                 # agent.md, agent-tools.md and project.example.md (a team's own files come in with --team-steering)
└── kr/                           # The ns CLI (Python 3.10+, uv)
    ├── src/nightshift/          # cli, commands, remote (runtime shell), sessions, aws, gitlocal, config, provisioning, doctor, console, extras, output, flow, merge, merge_remote, ship, wait, shard, pool, office
    │   └── templates/            # base.yaml (shared stack) and developer.yaml (per-developer stack)
    └── tests/                    # pytest: client, provisioning and templates, runtime scripts
```

- `/kr`: the command-line client and its CloudFormation templates (Python)
- `/kiro`: what runs on AgentCore: the image, job runner, health check and steering (Python, shell)
- `/docs`: project documentation

## API Documentation

Not applicable: this project exposes no HTTP API of its own. `ns` talks to AWS APIs and the AgentCore runtime shell.

## Troubleshooting

See [docs/troubleshooting.md](docs/troubleshooting.md). Start with `ns doctor`.

## Security

See [docs/security-guide.md](docs/security-guide.md). Its [incident runbook](docs/security-guide.md#incident-runbook) covers revoking keys, rotating Token Vault secrets, stopping runtimes and offboarding.

## Modification Guide

See [docs/modification-guide.md](docs/modification-guide.md) for steering files, the team steering bundle, project context and agent rules.

## Dependency Management

See [docs/dependency-management.md](docs/dependency-management.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Changelog

See [docs/changelog.md](docs/changelog.md).

## Credits

Built by the UBC Cloud Innovation Centre (UBC CIC). Powered by AWS.

## License

Released under the [MIT License](LICENSE). Notable dependencies keep their own licenses: [boto3](https://github.com/boto/boto3) and [bedrock-agentcore](https://github.com/aws/bedrock-agentcore-sdk-python) (Apache-2.0), [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), and [Playwright CLI](https://github.com/microsoft/playwright-cli) (Apache-2.0). Kiro CLI is subject to the [Kiro terms](https://kiro.dev), and Claude Code to Anthropic's terms.