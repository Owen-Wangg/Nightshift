# Design decisions and security model

Why Nightshift is built the way it is, what it protects against and what it does not. Every claim below names a file in this repository that backs it. Numbers that were never measured here are not given. For the commands themselves, start with the [user guide](user-guide.md).

## What it is

Nightshift (`ns`) runs a coding agent (Claude Code or Kiro) on its own Amazon Bedrock AgentCore microVM in your AWS account. The agent works on a git checkout and pushes an `agent/*` branch to your fork. A person opens the pull request and merges it. See [`architecture-deep-dive.md`](architecture-deep-dive.md) and the rules the agent gets in [`kiro/steering/agent.md`](../kiro/steering/agent.md).

## Threat model

The thing to protect is the developer's repository, their GitHub token and their AWS account. The agent is treated as a capable but fallible actor: it can misread a task, follow instructions hidden in a fetched page or repository file, or run a destructive command. The model is not assumed to be hostile, and the guard is not a sandbox against a determined attacker (see "Limits").

| Risk | Control | Where it is documented or tested |
| --- | --- | --- |
| Agent pushes to `main`, force pushes, or rewrites git config to redirect a push | Tool-layer guard hook | [`kiro/guard/README.md`](../kiro/guard/README.md), [`kiro/guard/hooks/guard.py`](../kiro/guard/hooks/guard.py), [`kiro/guard/test-guard.sh`](../kiro/guard/test-guard.sh) |
| Agent edits CI workflows, the guard's own files or the engine's config | Same hook (write checks on those paths) | [`kiro/guard/README.md`](../kiro/guard/README.md) |
| Agent reads credentials or the GitHub token helper | Hook blocks the credential files and commands; the helper only answers for the job's own repositories | [`docs/security-guide.md`](security-guide.md) (Jobs) |
| One developer reads another's files, secrets or logs | Own runtime, IAM role, Token Vault keys and S3 Files access point per developer | [`docs/security-guide.md`](security-guide.md) (Per-developer isolation), `kr/src/nightshift/templates/developer.yaml` |
| Job output fakes an exit status | Random per-run markers and checksummed log blocks | [`docs/security-guide.md`](security-guide.md) (Jobs) |
| Runaway model spend | Per-job cap, budgets and alarms (see "Cost controls") | [`docs/security-guide.md`](security-guide.md), `kr/tests/test_cost_controls.py` |
| Hostile text in job logs reaching the browser | `ns office` binds to `127.0.0.1`, nonce-protected scripts, `textContent` | [`docs/security-guide.md`](security-guide.md) (ns office) |

The red-team attempts that shaped the hook are in [`docs/research/guard-redteam.md`](research/guard-redteam.md), and the checks of how the engine treats a hook are in [`docs/research/guard-compat.md`](research/guard-compat.md) and [`docs/research/headless-kiro-capabilities.md`](research/headless-kiro-capabilities.md). Each experiment there ran once on kiro-cli 3.8.1, and the files say so.

## Why the hook is fail-closed

Probe results in [`kiro/guard/README.md`](../kiro/guard/README.md) ("Findings that shaped the design", finding 4): on the tested kiro-cli version a hook that exits 1, times out, or whose script is missing lets the tool call run. Only exit code 2 blocks. A guard that is skipped when it breaks protects nothing, so [`kiro/guard/hooks/run-guard.sh`](../kiro/guard/hooks/run-guard.sh) wraps `guard.py` and turns every outcome except a clean exit 0 into exit 2. It also:

- uses a timeout of 8 s, below the 10 s the hook config allows ([`kiro/guard/kr-guard.json`](../kiro/guard/kr-guard.json));
- uses absolute `/usr/bin` paths, a fixed `PATH` and a clean environment for Python, because the job controls the environment the hook inherits;
- falls back from the precompiled `guard.pyc` to `guard.py` when the pyc is stale or fails to load, so the check is never skipped.

The image build also fails if anything under `/app` or `/opt/kr` is writable by the agent user (`kiro/Dockerfile`), and `kiro/run.sh` refuses to start a guarded job when `run-guard.sh` is missing. Behaviour is covered by `kiro/guard/test-guard.sh` and the `kr/tests/test_guard_*.py` files, for example [`kr/tests/test_guard_hook.py`](../kr/tests/test_guard_hook.py).

## Why one microVM per developer

- **Isolation is by construction.** Each developer has their own runtime, role and storage access point, so a mistake in one developer's job cannot reach another's files ([`docs/security-guide.md`](security-guide.md)). The agent runs as an unprivileged user with no `sudo` ([`docs/user-guide.md`](user-guide.md#limitations)).
- **The laptop stays free.** Jobs run in tmux on the VM and keep going when the connection drops ([`docs/architecture-deep-dive.md`](architecture-deep-dive.md)).
- **Jobs of one developer share a session.** A session is one microVM until it idles out (1 hour by default), reaches 8 hours or is stopped, so state on the local disk is temporary. Only the mounted S3 Files folder survives, and `ns resume` rebuilds the workspace from a safety branch ([`docs/user-guide.md`](user-guide.md#what-survives-when-a-job-ends)).
- **Trade-off.** There is no shared multi-user server and no pooled capacity: each developer's account carries a runtime, and the shared NAT gateway, bucket and file system are fixed costs ([`docs/deployment-guide.md`](deployment-guide.md#cost-expectations)).

## Why a deterministic merge, not an LLM

When several agents each push a branch, `ns merge` combines them with a fixed script on the VM, not with another agent ([`docs/merge.md`](merge.md), code in `kr/src/nightshift/merge_remote.py`):

- The same input gives the same result and the run takes seconds. Branches are ordered by how much they conflict, each is merged with `--no-ff`, and every conflict is reported in one pass.
- The conflict policy is small and fixed: Markdown under `docs/` and changelog-like files are union-merged, and everything else is left unmerged and listed, never guessed.
- Nothing is pushed unless every branch merged and the tests passed, and only to a new `agent/integration-*` or `integration/*` branch, never to `main`, `master` or `develop`, and never with force.
- An agent is optional and bounded: with `--resolve`, one `ns run` job gets the conflict report after the clean part is pushed.

The cost of this choice is that real semantic conflicts are not resolved by default. Tests: [`kr/tests/test_merge.py`](../kr/tests/test_merge.py) and `kr/tests/test_merge_remote_job.py`.

## Cost controls

- **Per job (Claude only).** `ns run --max-usd N`, otherwise the stack parameter `JobMaxUsd` (default 20 USD), is passed to Claude Code as its budget, with at most 200 turns. The figure is estimated from tokens, so it is approximate ([`docs/security-guide.md`](security-guide.md), [`docs/deployment-guide.md`](deployment-guide.md)).
- **Per developer, opt-in.** `--monthly-budget` and `--budget-email` create an AWS Budgets budget on resources tagged `Owner` and CloudWatch alarms on runtime activity. Both are off by default ([`docs/security-guide.md`](security-guide.md), cost section).
- **There is no hard monthly cap.** Budgets and alarms only send email. They never stop a job or a runtime ([`docs/user-guide.md`](user-guide.md#cost-guardrails)). The per-job `--max-usd` is the only limit that stops a Claude job.
- **Kiro credits are outside all of it.** They are billed and capped in the Kiro account, and `ns status` shows `-` as the cost of a Kiro job ([`docs/user-guide.md`](user-guide.md#choosing-an-engine)).
- **Not covered.** The shared NAT gateway, ECR repository, bucket and file system carry no `Owner` tag, so they are in no developer's budget.

## Limits and non-goals

Each line has its source.

- **The guard is a heuristic safety net, not a permission boundary.** A script in another language, an obfuscated shell form or a push through an API call can get through. Server-side branch protection is the only complete control for `main` ([`kiro/guard/README.md`](../kiro/guard/README.md), "Known gaps").
- **Interactive `ns attach` sessions are not guarded** ([`kiro/guard/README.md`](../kiro/guard/README.md)).
- **Outbound internet is open** through the shared NAT gateway; there are no inbound ports and no access to private networks ([`docs/user-guide.md`](user-guide.md#limitations)).
- **No Docker, arm64 only, no root** in the session ([`docs/user-guide.md`](user-guide.md#limitations)).
- **No hard spend cap and no Kiro cost view** (see "Cost controls").
- **Supported Regions** are the six listed in the [README](../README.md) and the [getting started page](getting-started.md).
- **Not a hosted service or a multi-user server.** Each developer deploys into an AWS account they may create resources in ([`docs/getting-started.md`](getting-started.md)).
- **No pull requests opened by the agent.** It pushes a branch and prints a compare link; a person opens the pull request ([`kiro/steering/agent.md`](../kiro/steering/agent.md)).
- **Documented timings are not benchmarks.** Figures such as the cold-start time are reported with their qualifier in [`docs/research/cold-exec.md`](research/cold-exec.md), which says which parts were not measured. This page makes no speed, cost-saving or adoption claims.

## Alternatives

Comparable products (GitHub Copilot coding agent, Kiro cloud sessions, Kiro Crew and others) are compared in [`docs/research/compare-alternatives.md`](research/compare-alternatives.md) (researched 2026-12-08), [`docs/research/compare-kiro-cloud.md`](research/compare-kiro-cloud.md) and [`docs/research/compare-kiro-crew.md`](research/compare-kiro-crew.md). Vendor facts change, so read the date in each file before relying on it, and treat items marked UNVERIFIED there as unconfirmed.
