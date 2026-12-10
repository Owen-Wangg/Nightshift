### Added (claude guard)
- The kr-guard hook now covers Claude Code tool calls (`Bash`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Read`, `Glob`, `Grep`, `WebFetch`, `Agent`/`Task`). It protects Claude Code configuration (`.claude/` in a repository, `~/.claude` except session state, `~/.claude.json`, `/etc/claude-code`, `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md`) and blocks a nested `claude` run with `--settings`, `--dangerously-skip-permissions`, `--permission-mode`, `--mcp-config` or `disableAllHooks`. `claude --version` and `--help` still work.

### Fixed (claude guard)
- `npm install --prefix /tmp/cc @anthropic-ai/claude-code` is no longer blocked as a "script written and run in one command". A script that is really written and run in one command is still blocked.
