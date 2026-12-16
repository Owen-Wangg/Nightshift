### Guard: close three bypasses, fewer false positives

- Blocks `function name { git push origin main; }; name`, a python, node, perl or ruby script that is written and run in one command and mentions a push or a protected path, and a bare push after `git switch main`, `git checkout main`, `git branch -m main` or `git symbolic-ref HEAD refs/heads/main` in the same command.
- Allows `git remote add <name> <url>` for names other than `origin` and `upstream` (when the command has no push), and the git config keys `push.default` (`simple`, `current`), `http.sslVerify` (`true`), `core.editor` (bare editor name), `commit.template`, `diff.tool` and `merge.tool`.
- Block hints now follow the rule that fired: `env`, notes files (`AGENTS.md`, `CLAUDE.md`), `git remote`, scripts written and run in one command, and the unknown HEAD case each have their own text.
- Fixes the case count and two overstated rows in `kiro/guard/README.md`.
