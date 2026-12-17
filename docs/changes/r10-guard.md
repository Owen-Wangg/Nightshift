### Fixed (ns-guard)
- The guard now runs as `/usr/bin/python3 -I -S` and blocks writes to Python start-up files (`usercustomize`, `sitecustomize`, `.pth`).
- Unquoted heredoc bodies are scanned for `$(..)` and backtick commands. `(( 1<<2 ))` and `$[1<<2]` no longer open a fake heredoc, and a heredoc whose delimiter is never found is blocked.
- `xargs git` and `find -exec git` with no readable subcommand are blocked.
- `perl -e`, `ruby -e`, `node -e`, `php -r`, `deno eval`, `tmux`, `screen` and `gawk system()` one-liners that run `git` are checked like `python3 -c`.
- `git clone`, `init`, `submodule` and `worktree` check `-c` and `--config` keys against the config allowlist (for example `core.hooksPath`).
- `test-guard.sh e2e` reports SKIP when `kiro-cli` is missing and needs the `ns-guard BLOCKED` text before a blocked case passes.
