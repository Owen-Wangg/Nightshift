# Documentation index

Pages are listed in the order a new reader needs them. The top-level [README](../README.md) comes first.

## Start here

1. [Getting started](getting-started.md): what you need and the first steps, for a solo developer or a new team member.
2. [User guide](user-guide.md): every `ns` command, the engines, the guard and cost guardrails. The longest page; use its table of contents.
3. [Design decisions and security model](design.md): why it is built this way, the threat model, cost controls and the limits.

## How it works

- [Architecture deep dive](architecture-deep-dive.md): the numbered walkthrough of the architecture diagram.
- [Security guide](security-guide.md): what the CloudFormation templates and client enforce, and what they leave to you.
- [`kiro/guard/README.md`](../kiro/guard/README.md): the guard hook rules and the known gaps.

## Operate it

- [Deployment guide](deployment-guide.md): account setup for leads, session lifecycle, cost expectations.
- [Troubleshooting](troubleshooting.md): `ns doctor` output, common errors, exit codes.
- [Dependency management](dependency-management.md): where each dependency is declared and pinned.
- [Modification guide](modification-guide.md) and [Steering and environment guide](steering-and-environment-guide.md): change what the agent does and knows.

## Commands in depth

- [flow](flow.md): one manifest for plan, work, test, review, fix and integrate.
- [evals](evals.md): `ns eval` runs a fixed set of small coding tasks on an engine and reports pass rate, cost and time.
- [merge](merge.md): deterministic merge of many branches into one tested integration branch.
- [shard](shard.md): split one pytest run across several microVMs.
- [office](office.md): the local read-only web page that shows your jobs.

## Evidence and history

- [Research notes](research/README.md): one line per file; the comparisons and the guard experiments are the ones to read first.
- [Changelog](changelog.md): generated from the fragments in `docs/changes/` by `tools/build_changelog.py`. It is long and detailed, so read it by section, not top to bottom. Do not edit it by hand.
