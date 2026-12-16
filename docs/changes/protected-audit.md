### Added (protected-path audit)
- `result.json` has a `protected` key: the workflow, agent-config (`CLAUDE.md`, `AGENTS.md`, `.mcp.json`) and, with `--protect-tests`, test files a job changed, found from committed, uncommitted, untracked, side-branch and skipped files. Detect only: nothing is blocked or reverted.
- The job log gets one `warning: protected path changed` line per path (first 20), and `ns logs` prints one line when any were found.
- The image's source label points at `Owen-Wangg/Kiro-AgentCore`.
