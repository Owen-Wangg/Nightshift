# Research notes

Engineering notes written while building Nightshift. They are dated snapshots, not specifications: each file states what was and was not measured, and vendor facts can be out of date. For current behaviour, use the pages in [docs](../README.md).

## Read first

- [`compare-alternatives.md`](compare-alternatives.md): comparable self-hosted and hosted coding-agent products, from vendor documentation (dated 2026-12-08, anything unconfirmed is marked UNVERIFIED).
- [`compare-kiro-cloud.md`](compare-kiro-cloud.md): Kiro cloud sessions and Kiro Web, compared with this project.
- [`compare-kiro-crew.md`](compare-kiro-crew.md): Kiro Crew, compared with Kiro cloud sessions.
- [`guard-redteam.md`](guard-redteam.md): attempts to bypass the guard hook, each experiment run once.
- [`guard-compat.md`](guard-compat.md): how `kiro-cli chat --agent` with the guard differs from running without an agent.
- [`headless-kiro-capabilities.md`](headless-kiro-capabilities.md): what headless kiro-cli supports (hooks, flags), probed on one version.
- [`agent-workflow-best-practices.md`](agent-workflow-best-practices.md): ranked practices for agent workflows (orchestration, handoffs, reviewers, fix loops).

## Performance notes

- [`cold-exec.md`](cold-exec.md): why the first `ns exec` on a new session is slow; says which VM-side numbers were not measured.
- [`speed-verification.md`](speed-verification.md): re-measurement of job-start phases on one machine; network phases are not measured.

## Design prototype

- [`office-layout-place.md`](office-layout-place.md): prototype of the room layout of `ns office`; the final layout is in [`office.md`](../office.md).

## Process notes (lower priority)

- [`agent-time-breakdown.md`](agent-time-breakdown.md): where time went in 25 recent `ns run` jobs, a snapshot from one day.
- [`test-job-ids.md`](test-job-ids.md): why tests use unique job ids so parallel suites do not kill each other.
