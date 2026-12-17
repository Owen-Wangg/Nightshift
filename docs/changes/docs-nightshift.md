### Changed (docs: Nightshift)
- The README and the user guide now open with what Nightshift does: it runs coding agents (Claude Code by default) on their own cloud machine in your AWS account, so your laptop stays free and the work continues while you sleep. Kiro is described as an optional second engine, and its Kiro-only parts (`ns attach`, the repository's `.kiro/` configuration) stay documented in labelled Kiro sections.
- Every command example and prose mention in the README, `CONTRIBUTING.md` and the guides now says `ns`. `night` still works as an alias (the README and the user guide say so once near the top). The runtime script `ns-remote`, the `NS_*` variables and the `ns/`, `kiro/` and `nightshift` names are unchanged.
- The docs tests accept `ns` or `night` as the command prefix and still check every command and flag in the docs against `ns/src/nightshift/cli.py`.
- The settings folder is now `~/.nightshift`. The old `~/.kiro-remote` is still read when it is the only one, and `ns migrate` copies it.
- `result.json` records `engine`, `model` and `usage` (`cost_usd`, `cost_source`, `turns`, `duration_ms`) for every job.
- A repository `AGENTS.md` is read like `CLAUDE.md`, by the Claude engine as project notes and by the Kiro engine in the prompt. The modification guide has a new section on repository notes.
