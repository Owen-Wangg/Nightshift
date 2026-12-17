# Nightshift

**Hand a coding task to an AI agent that works on its own cloud machine in your AWS account, and come back to a pushed `agent/*` branch.**

Coding agents tie up your laptop and run with whatever access you have. Nightshift gives each developer a private microVM on Amazon Bedrock AgentCore (their own role, keys and storage, nothing shared), so you hand off a task with one command, close the lid, and the work continues. A fail-closed guard hook blocks pushes to `main` and edits to protected files, Claude jobs have a spend limit, and `ns merge` combines many agents' branches into one tested branch without an AI. The same machine also runs slow builds and test suites (`ns exec`, `ns shard`).

![Nightshift office with generated jobs](docs/media/office-demo.png)

*`ns office` with generated demo data (`?demo=1`), not a real account. You can run it without AWS from a checkout, see [docs/office.md](docs/office.md).*

```bash
uv tool install "git+https://github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr"
ns onboard --profile <PROFILE> --region <REGION>   # once; a lead sets up the account first, see Getting started
cd path/to/your-git-repo
ns run "Explain what this repository does"         # code changes end as an agent/* branch on your fork
ns office                                          # watch jobs as characters
```

Architecture: [diagram below](#high-level-architecture) and its [Mermaid source](docs/media/architecture.mmd). Why it is built this way: [docs/design.md](docs/design.md). What it does not do: [Limits](#limits).

### Facts about the repository

Counted at commit `b0aa94a` and rounded; the counts drift as the code changes.

- Client: about 15,500 lines of Python in `kr/src` (`git ls-files kr/src | grep '\.py$' | xargs cat | wc -l`) and 29 `ns` commands (`ns --help`).
- Tests: 230+ test files and about 3,000 test functions (`ls kr/tests/test_*.py | wc -l`; `grep -rhE '^\s*def test_' kr/tests | wc -l`). The coverage floor is 85 (`fail_under` in `kr/pyproject.toml`); the real coverage has not been measured for this page.
- CI: 6 jobs in `.github/workflows/ci.yml` (kr, runtime, iac, sast, secrets, image).
- Eval harness: `ns eval` runs fixed tasks and grades them with hidden tests ([docs/evals.md](docs/evals.md)). There is no published score: run it yourself.
- Not measured, so not claimed: cost per job, speed-up, number of users.

### Security controls

The guard is defense in depth, a heuristic safety net and not a permission boundary; the hard controls are file permissions and branch protection ([Security Guide](docs/security-guide.md), [red-team notes](docs/research/guard-redteam.md)). Each row names the code and a test that checks it.

| Control | Where | Test |
| :--- | :--- | :--- |
| Hook blocks pushes to `main`, `master` and `develop`, force pushes and git config that hides a push; any hook error is a block | `kiro/guard/hooks/guard.py`, `kiro/guard/hooks/run-guard.sh` | `kr/tests/test_guard_hook.py::test_hook_blocks`; `bash kiro/guard/test-guard.sh` |
| The repository's `.kiro/settings`, hooks and agents are set aside before a Kiro job | `kiro/run.sh` | `kr/tests/test_image_scripts.py::test_quarantine_moves_repo_mcp_hooks_and_agents_but_keeps_steering` |
| One developer cannot mount another's storage folder | `nightshift/templates/developer.yaml` (`s3files:AccessPointArn`) | `kr/tests/test_templates.py::test_root_access_and_log_group_listing_stay_scoped_as_documented` |
| Job output cannot forge a job's exit status (random per-run marker) | `kiro/kr-remote` | `kr/tests/test_client.py::test_output_cannot_forge_the_exit_marker_or_lose_blank_lines` |
| `ns exec` leaves out files that hold a private key or token, also across read-chunk boundaries | `nightshift/gitlocal.py` | `kr/tests/test_scan_chunks.py` |
| `--max-usd` must be a positive number | `nightshift/cli.py` | `kr/tests/test_cli_main.py::test_max_usd_must_be_a_positive_number` |

### How it is tested

- Unit and integration tests in `kr/tests` (pytest, in parallel), with a coverage floor of 85.
- The guard hook has its own case suite, `kiro/guard/test-guard.sh`, run by `tools/check.sh` and by CI.
- Chromium tests for the office page, switched on with `KR_BROWSER_TESTS=1`; they skip otherwise.
- The in-VM job runner `kiro/kr-remote` must stay Python 3.9 compatible and is linted with a 3.9 target; the client's tests also run on Python 3.10.
- `tools/check.sh` runs the checks in parallel locally; CI adds cfn-lint, Checkov, Bandit, Semgrep, `pip-audit`, gitleaks, ShellCheck, Hadolint and a Trivy scan.
- Docs tests (`kr/tests/test_docs*.py`) fail when links, commands or the directory tree below drift from the code.

## What it is

Nightshift runs coding agents (Claude Code by default) on their own cloud machine in your AWS account, so your laptop stays free and the work continues while you sleep. You hand a task to the agent with one command, close the lid, and come back to a pushed `agent/*` branch and a link for opening the pull request. The same machine also runs slow builds and test suites. It is built on Amazon Bedrock AgentCore: each developer gets a private microVM (2 vCPU and 8 GB by default, bursting up to 8 vCPU and 32 GB) with their own keys, so nothing is shared between developers. `ns office` opens a local pixel-art office where each of your jobs is a small character at work.

The command is `ns` (the longer alias `night` works too). The old name `kr` stays a working alias, so existing scripts keep running. The Python package is still `nightshift` and the repository is still named Kiro-AgentCore for now. See [Names](CONTRIBUTING.md#names).

- **Claude Code on Amazon Bedrock** is the default engine. It uses the runtime's IAM role, so it needs no extra key. The usage is billed to your AWS account, and each Claude job has a per-job spend limit (`--max-usd`, default 20 USD). There is no hard monthly cap: budgets only send email. It reads the repository's `CLAUDE.md` and `AGENTS.md`; the repository's `.claude/` settings and MCP servers are ignored.
- **Kiro** (kiro-cli) is an optional second engine. It needs a Kiro Pro+ subscription and a Kiro API key. Kiro credits are billed and capped in your Kiro account; AWS budgets and `--max-usd` do not see them. Both engines run with the same guard, branches, logs and `ns office`. Only Kiro reads the repository's `.kiro/` configuration, and `ns attach` (a live tmux session) is Kiro only; those parts stay documented in labelled Kiro sections.

You use Nightshift through `ns`, an installable command-line tool. Nobody needs Docker, Node.js or CDK on their laptop.

| Index | Description |
| :---- | :---------- |
| [Getting started](docs/getting-started.md) | New here, or setting it up alone: what you need, both roles, a first job, a glossary |
| [First 15 minutes](#first-15-minutes) | Install, onboard and run a first job |
| [Commands](#commands) | The everyday commands and where each is explained |
| [High-Level Architecture](#high-level-architecture) | How ns, the runtime, storage and keys fit together |
| [Design decisions](docs/design.md) | Why it is built this way |
| [Limits](#limits) | What it does not do |
| [Deployment Guide](#deployment-guide) | Account setup for leads, developer onboarding, cleanup |
| [User Guide](#user-guide) | Everyday `ns` commands |
| [Directories](#directories) | Repository layout |
| [API Documentation](#api-documentation) | Why there is none |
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
uv tool install "git+https://github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr"   # a fork installs the same way: replace Owen-Wangg with the fork owner
aws sso login --profile <PROFILE>
ns onboard --profile <PROFILE> --region <REGION>   # prints a plan and asks to confirm, then asks for engines (default: claude), a GitHub token, a monthly budget and an alert email; 3 to 5 minutes
cd path/to/your-git-repo                           # ns exec and ns run work from inside a git repository
ns exec "echo hi"                                  # runs on your local files, no AI
ns run "Explain what this repository does"         # runs on Claude by default (--engine kiro for Kiro); sees only what is pushed to GitHub; code changes end as an agent/* branch
ns stop                                            # end the session so it stops billing
```

Before you start you need `uv`, `git` with read access to the repository, and the AWS CLI v2 for `aws sso login`. `ns ship` also needs `gh`. Supported Regions are `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1` and `ca-central-1`. Each engine needs:

- **Claude:** an AWS account where Anthropic models are enabled in Amazon Bedrock. By default ns calls Bedrock in `ca-central-1` through the `us.` cross-Region inference profiles for Sonnet, Haiku and Opus (the stack parameters `BedrockRegion` and `BedrockProfilePrefix` change this). `global.` profiles are denied.
- **Kiro:** a Kiro Pro+ subscription and a Kiro API key from [app.kiro.dev](https://app.kiro.dev).

Both need a GitHub fine-grained token. Run `ns doctor` if anything fails (it works before onboarding too and ends with the next step). On your own, with no lead? See [Getting started](docs/getting-started.md). The [User Guide](docs/user-guide.md#first-15-minutes) explains each step, and [Choosing an engine](docs/user-guide.md#choosing-an-engine) covers switching.

## High-Level Architecture

The following architecture diagram illustrates the AWS components used to deliver the solution. For an in-depth explanation of every component, see the [Architecture Deep Dive](docs/architecture-deep-dive.md). The numbered badges in the diagram match the numbered steps of its walkthrough. Optional components (AWS Budgets budgets, Amazon SNS and two CloudWatch activity alarms) exist only when a monthly budget above 0 and an alert email are both set: `ns onboard` asks for them, or you pass `--monthly-budget` and `--budget-email`.

![Architecture Diagram](./docs/media/architecture.png)

> Editable source: [`docs/media/architecture.drawio`](docs/media/architecture.drawio). A text version of the diagram is [`docs/media/architecture.mmd`](docs/media/architecture.mmd).

## Limits

- There is no hard monthly spend cap: budgets only send email, and the per-job `--max-usd` is estimated from tokens. Kiro credits are outside AWS budgets.
- The guard is a heuristic, not a sandbox; a determined agent can get around it. Protect `main` with server-side branch protection.
- `ns run` sees only what is pushed to GitHub; `ns exec` sends your local changes.
- Eval results, cost per job and speed-ups have not been measured or published.
- More in the [User Guide](docs/user-guide.md#limitations) and the [Security Guide](docs/security-guide.md#known-gaps).

## Deployment Guide

See [docs/deployment-guide.md](docs/deployment-guide.md), including its [cost expectations](docs/deployment-guide.md#cost-expectations). A lead runs `ns admin deploy-base` and `ns admin build-image` once per account; each developer then runs `ns onboard`.

## User Guide

See [docs/user-guide.md](docs/user-guide.md). Install with `uv tool install "git+https://github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr"` (a fork installs the same way: replace `Owen-Wangg` with the fork owner), then work from inside a git repository.

## Commands

| Task | Command | Details |
| :--- | :------ | :------ |
| Run a task on the agent | `ns run "..."` (`--engine kiro`, `--max-usd N`, `--protect-tests`) | [User Guide](docs/user-guide.md) |
| Run a command, no AI | `ns exec "cmd"` | [User Guide](docs/user-guide.md) |
| See jobs, cost and why one failed | `ns status` (`--json` for scripts), `ns sessions` | [User Guide](docs/user-guide.md) |
| Read a job's output | `ns logs`, `ns fetch` | [User Guide](docs/user-guide.md) |
| Continue or stop a job | `ns resume`, `ns cancel`, `ns stop` | [User Guide](docs/user-guide.md) |
| Many jobs at once | `ns fan prompts.txt --wait`, `ns wait JOB... --report`, `ns pool start N` | [User Guide](docs/user-guide.md) |
| Plan, work, test, review in one pipeline | `ns flow flow.yaml --repo OWNER/NAME` | [docs/flow.md](docs/flow.md) |
| Split a slow test suite | `ns shard` | [docs/shard.md](docs/shard.md) |
| Merge many `agent/*` branches, open a PR | `ns merge`, `ns ship` | [docs/merge.md](docs/merge.md) |
| Measure the agent on fixed tasks | `ns eval list`, `ns eval setup`, `ns eval run --tasks t01,t02 --max-usd-total 4 --yes` | [docs/evals.md](docs/evals.md) |
| Watch jobs as characters | `ns office` | [docs/office.md](docs/office.md) |
| Switch engine | `ns engine kiro`, `KR_ENGINE` | [Choosing an engine](docs/user-guide.md#choosing-an-engine) |
| Keys, upgrade, leave | `ns keys`, `ns upgrade`, `ns offboard` | [User Guide](docs/user-guide.md) |
| Check your setup | `ns doctor` | [Troubleshooting](docs/troubleshooting.md) |

Run `ns pool start N` to keep N warm sessions; every claim of a pool session starts a background top-up (`KR_POOL_TOPUP=0` turns it off).

`ns status` shows a COST and a TIME column per finished job, a WHY column for failed jobs and a `Today: $X across N jobs` line; `ns logs` and `ns wait --report` print one cost line. If an engine stops a job (no credits, throttling, no model access), ns prints the command that continues on the other engine and never switches by itself. The exit codes are in the [troubleshooting guide](docs/troubleshooting.md#ns-exit-codes). The data residency table is in the [Security Guide](docs/security-guide.md#claude-engine-data-residency-iam-and-guard).

## Directories

```text
├── .github/                      # CI workflow (ruff, pytest, pip-audit, cfn-lint, Checkov, Bandit, Semgrep, gitleaks, image build and scan), version-drift check and Dependabot
├── CONTRIBUTING.md               # How to set up, test and submit changes
├── ci/                           # Scanner image for the CI security checks
├── LICENSE                       # MIT
├── docs/                         # Guides
│   ├── media/                    # Architecture and network diagrams (.drawio sources, .png exports)
│   ├── changes/                  # One changelog fragment per change
│   └── research/                 # Background notes on agent workflows and the guard
├── tools/                        # check.sh (all checks in parallel) and build_changelog.py
├── kiro/                         # The agent image for both engines (Python, shell)
│   ├── Dockerfile                # Amazon Linux image: Node, AWS CLI, CDK, uv, kiro-cli, Claude Code, Playwright CLI, tmux
│   ├── kr-remote                 # Job runner inside the microVM, driven by ns (Python 3.9)
│   ├── run.sh                    # Starts the chosen engine (Claude Code with the runtime role, or kiro-cli with the Kiro key from Token Vault)
│   ├── claude/                   # Claude Code managed settings and the log helper
│   ├── warmup.py                 # Warms the runtime before the first job
│   ├── pip-constraints.txt       # Pinned Python packages for the image
│   ├── healthcheck.py            # /ping endpoint (HealthyBusy while a job runs)
│   ├── git-credential-tokenvault # git credential helper: GitHub token from Token Vault on demand
│   ├── .hadolint.yaml            # Hadolint rules the image build ignores on purpose
│   ├── ruff.toml                 # Lint settings for the Python 3.9 files in kiro/
│   ├── guard/                    # kr-guard agent, hook (guard.py, run-guard.sh) and test-guard.sh
│   ├── steering/                 # agent.md, agent-tools.md and project.example.md (a team's own files come in with --team-steering)
└── kr/                           # The ns client (the directory keeps its old name)
    ├── src/nightshift/          # cli, commands, remote (runtime shell), sessions, aws, gitlocal, config, provisioning, doctor, console, extras, output, flow, merge, merge_remote, ship, wait, shard, pool, office, evals
    │   └── templates/            # base.yaml (shared stack) and developer.yaml (per-developer stack)
    └── tests/                    # pytest: client, provisioning and templates, runtime scripts
```

- `/kr`: the command-line client (`ns`; the directory name is a leftover from the old `kr` name, see [Names](CONTRIBUTING.md#names)) and its CloudFormation templates (Python)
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

Created and maintained by Owen Wang (107 of the 112 commits at `b0aa94a`, from `git log --format=%an | sort | uniq -c`); started at the UBC Cloud Innovation Centre (UBC CIC). The other 5 commits are by other contributors. Powered by AWS.

## License

Released under the [MIT License](LICENSE). Notable dependencies keep their own licenses: [boto3](https://github.com/boto/boto3) and [bedrock-agentcore](https://github.com/aws/bedrock-agentcore-sdk-python) (Apache-2.0), [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), and [Playwright CLI](https://github.com/microsoft/playwright-cli) (Apache-2.0). Kiro CLI is subject to the [Kiro terms](https://kiro.dev), and Claude Code to Anthropic's terms.
