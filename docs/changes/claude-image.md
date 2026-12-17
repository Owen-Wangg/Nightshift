### Claude Code in the agent image

The image now installs Claude Code 2.1.341 (official native linux-arm64 binary, SHA-256 pinned) at `/usr/local/bin/claude`, copies `kiro/claude/` to `/opt/ns/claude/`, and installs a root-owned `/etc/claude-code/managed-settings.json` that runs the guard as a PreToolUse hook for every tool, turns off telemetry and auto-update, and sets `allowManagedHooksOnly`. The kiro engine is unchanged.
