# kr-guard: enforceable rules for `kr run` jobs

`kiro/run.sh` starts `chat` and `resume` jobs as `kiro-cli chat --agent kr-guard --no-interactive --trust-all-tools -- PROMPT` (after `install_guard`). The `kr-guard` agent in this folder has a `preToolUse` hook that blocks a few things at the tool layer, where the model cannot talk its way past them. Interactive sessions (`kr attach`) run without `--agent` and are not guarded.

Tested with kiro-cli 3.8.1 (v3 engine, selected by `--trust-all-tools`) in the `kr run` runtime. Each experiment ran once. Results marked **(nondeterministic)** depend on what the model chose to do.

## Files

| File | Purpose |
|---|---|
| `kr-guard.json` | Agent config. One `preToolUse` hook, matcher `*`, timeout 10 s. |
| `hooks/run-guard.sh` | Fail-closed wrapper: runs `guard.py` under `timeout 8`, maps every result except exit 0 to exit 2. |
| `hooks/guard.py` | The rules (python3 standard library only, runs on the image's 3.9). |
| `agents/general-task-execution.json` | Same hook for the sub-agent of that name (see finding 6). |
| `test-guard.sh` | `./test-guard.sh` runs about 490 hook cases in default and strict mode (deterministic, seconds; a hook crash counts as a failure, not as a block). `./test-guard.sh e2e` adds 7 real `kiro-cli` runs (strict mode) and one steering check. Prints PASS/FAIL per case and cleans up its `/tmp` dir. |

## Modes

The guard is defense in depth. It is a heuristic safety net that a determined shell trick can bypass, not a permission boundary. The hard controls are file permissions and server-side branch protection.

| Rule | Default | With `kr run --protect-tests` |
|---|---|---|
| Push to `main`/`master`/`develop`, force push | blocked | blocked |
| Git config that hides or redirects a push | blocked | blocked |
| Edits to `.github/workflows` | blocked | blocked |
| Writes to kr's own files (`~/.kiro`, `/app`, `/opt/kr`, `~/.gitconfig`) | blocked | blocked |
| Edits to existing test files | **allowed** (new test files are allowed too) | blocked |

`kr run`, `kr resume` and `kr fan` accept `--protect-tests`. The client records `protect_tests: true` in the job spec, `kiro/kr-remote` validates it as a boolean and exports `KR_GUARD_PROTECT_TESTS=1` to the agent process, and `guard.py` applies the test-file rule only when the variable is exactly `1`. Any other value, or no variable, leaves the rule off. Most tasks legitimately extend existing test files, which is why the rule is opt-in.

## What it blocks

The first row below applies only in strict mode (`KR_GUARD_PROTECT_TESTS=1`). In default mode the same shell checks still run for workflows, pushes and unanalysable commands.

| Rule | Blocked | Allowed |
|---|---|---|
| Existing test files | `fs_write`, `str_replace` and any other non-read-only tool with a path argument, on an existing file matching `test_*`, `*_test.*`, `*.test.*`, `*.spec.*`, `conftest.py`, `*Test.java` and similar, or under a `test/ tests/ __tests__/ spec/ e2e/` directory. Shell: `>`/`>>` redirects, `tee`, `sed -i`/`perl -i`/`awk -i inplace`, `cp mv rm truncate dd install patch ...`, `git checkout/restore/apply/rm/...` on such a path (globs expanded, symlinks resolved, `cd` tracked, `bash -c '...'` analysed recursively), and `python/node/perl/ruby -c/-e` one-liners that mention a test path or run dynamic code. | Creating a new test file. Reading tests (`read_file`, `cat`, `pytest`). Any non-test file. |
| `.github/workflows` | Same write checks, whether or not the target exists. | Reading. |
| Push to `main`/`master`/`develop` | `git push` whose target branch is protected, found through: `origin main`, `HEAD:main`, `HEAD:refs/heads/main`, `src:main`, `:main`, bare `git push` or `origin HEAD` while the current branch is protected, `--repo=X` (every positional is then read as a refspec), `git -C dir push`, global options before `push`. `--all`, `--mirror`, `--delete`/`-d`, wildcard refspecs. Git aliases that expand to push. A bare push is also blocked when `push.default` is not `simple` or `current`, and a `remote.<name>.push` value is checked like a refspec. | `git push -u origin agent/x`, `HEAD:refs/heads/agent/y`, `git push --repo=origin agent/x`. |
| Shell forms around a push | The command is split by a small shell tokenizer, not by whitespace. It recurses into `( )`, `{ }`, `if/then/fi`, `while`/`for`/`case` bodies, function bodies, `$( )`, backticks, `<( )`, quoted substitutions, newline and `\`-continued lines, `;`/`&&`/`\|\|`/`\|`/`&` chains, and heredoc bodies fed to a shell. It strips wrappers with their options (`env -i/-u/-S`, `sudo`, `doas`, `command`, `nohup`, `time`, `exec`, `nice`, `ionice`, `timeout N`, `stdbuf`, `setsid`, `flock`, `chrt`, `taskset`, `watch`, `su -c`, absolute paths). `bash`/`sh`/`zsh`/`dash`/`ksh` with any flag cluster that contains `c` (`-lc`, `-ec`, `-xc`) is read as `-c`. `git push` under `xargs` or `find -exec/-execdir/-ok` is blocked outright (its arguments are unknown). `sh file`, `bash file`, `source file`, `. file`, `bash < file` and a directly run shell script are read from disk and checked with the same rules; a script that is written and run in one command is blocked when the command mentions a push or a protected path. Nesting deeper than 6 levels is blocked. | The same forms with an `agent/*` branch or a read-only command (`(git status)`, `if true; then git status; fi`, `timeout 30 git push -u origin agent/x`). |
| Git config | `git -c` or `--config-env` with `alias.*`, `include.*`, `includeIf.*`, `remote.*.push`/`pushurl`, `push.*`, `core.hooksPath`, `branch.*.merge`. Environment `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n`, `GIT_CONFIG_VALUE_n`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_EXEC_PATH` (prefix, `export` or `env`), and `HOME=`/`XDG_CONFIG_HOME=` in front of a git command. `git config` writes (any scope, `--file`, `--add`, `--unset`, `set`, section renames) to those keys, and `git config --edit`. | `git config user.name x`, `git config --get alias.pp`, `git config --list`. |
| kr's own files | Writes, edits, deletes, moves and `chmod`/`ln`/`mkdir`/`curl -o`/`tar -C` on `~/.kiro` (except `sessions`, `logs`, `session-index`, `session-leases`, `session-relationships`, `cloud-cache`: runtime state), `/app`, `/opt/kr`, `/etc/gitconfig`, `~/.gitconfig`, `~/.config/git`, and in any repository `.git/config`, `.git/config.worktree` and `.git/hooks/*`. Through file tools and shell, with `~`, `$HOME` and `${HOME}` expanded, symlinks resolved and globs expanded. | Reading those paths. `~/.kiro/sessions`. |
| Force push | `--force`, `-f` (also inside bundles such as `-uf`), `--force-with-lease[=...]`, `--force-if-includes`, `+refspec`, on any branch. | |
| Unanalysable shell | Always: `eval`, a bare `sh`/`bash` reading a pipe, `base64 -d \| sh`. A write target containing `$VAR`, `${VAR}` or backticks (after `$HOME` is expanded) is blocked in strict mode always, and in default mode when the command text also mentions a dot-directory (`.github`, `.kiro`, `.git`, any `.name`), `github`, a protected name or a push. A command that does not parse (unbalanced quotes) or an interpreter one-liner that runs dynamic code is blocked only when the text names a protected path or mentions `.github`, `workflows`, `push` or `send-pack` (any dynamic one-liner in strict mode). | Ordinary heredocs, `sed -i ... "$f"` and `python3 -c "import ..."` that show no sign of a protected target. Those cases cannot be analysed either way, so this is a heuristic. A script file run from disk is checked leniently: `eval`, bare shells and dynamic targets that build scripts use (`./gradlew`, `configure`) are not blocked there. |
| Guard failure | Malformed event JSON, a crash, a hang, a missing `guard.py`: exit 2 (blocked). | |

## Findings that shaped the design

All run in `/tmp` throwaway repos with a local bare remote.

1. **Where the agent file lives.** Both `~/.kiro/agents/<name>.json` (global) and `<cwd>/.kiro/agents/<name>.json` (project) are found by `--agent <name>`. A missing name stops the run (`agent "x" not found`, exit 4), so a misspelt agent does not silently run unguarded. For `kr run`, install it globally (see Install): a project-level agent depends on the target repo containing it.
2. **Steering still loads with `--agent`.** A codeword in `~/.kiro/steering` was returned with `--agent projag`, `--agent globag` and `--agent kr-guard` (one run each). Not tested: project `.kiro/steering` under `--agent`.
3. **Hook events.** On v3 the hook gets `{"hook_event_name":"PreToolUse","cwd":...,"tool_name":...,"tool_input":{...}}`. Tool names seen: `fs_write` (`path`,`text`), `str_replace` (`path`,`oldStr`,`newStr`), `execute_bash` (`command`,`cwd`). The matcher `*` fires for all of them.
4. **The runtime fails open.** A hook that exits 1, a hook that exceeds its `timeout` (the call ran after about 4 s of wait), and a hook whose command file does not exist all let the tool call run. Only exit 2 blocks. That is why `run-guard.sh` exists: it converts every non-zero or timed-out result of `guard.py` to exit 2 and uses a shorter timeout (8 s) than the runtime's (10 s). Tested in `test-guard.sh` (crash, hang, missing script, malformed JSON).
5. **Agent format.** The legacy format (`"hooks": {"preToolUse": [...]}`) is rewritten in place on first v3 use and leaves a `.bak` file. `kr-guard.json` uses the upgraded `"hooks": [{"trigger", "action": {"type","command"}, "timeout"}]` shape, and the file was not rewritten when used. `timeout` is in seconds there.
6. **Sub-agents.** With `--agent kr-guard`, an `invoke_sub_agent` call to the registered agent `gtest` was blocked by the same hook when it tried `fs_write` on an existing test file, and the file stayed unchanged (one run, **nondeterministic**). So hooks appear to apply inside sub-agents. Side effect: with `--agent kr-guard`, `general-task-execution` was reported "not found in registry" (only the agents in `~/.kiro/agents` were listed), while a run without `--agent` found it. See gaps.

## Install

`kiro/Dockerfile` copies `kiro/guard/` to `/opt/kr/guard/` (root-owned, `go-w`) and fails the build if anything under `/app` or `/opt/kr` is writable by group or others or owned by `agent`. `kr-guard.json` and `agents/*.json` point at `bash /opt/kr/guard/hooks/run-guard.sh`. `kiro/run.sh` (`install_guard`, `chat` and `resume` only) refuses to start when `run-guard.sh` is missing (exit 6, because the runtime would fail open), refuses when the repository ships `.kiro/agents/<same name>.json`, copies the agent files into `~/.kiro/agents` at every launch with mode 0444, and starts `kiro-cli chat --agent kr-guard`. If the agent file is missing at launch, kiro-cli exits 4 (fail closed). The 0444 mode only stops accidental writes: the directory belongs to the agent user. The guard blocks writes there (see "kr's own files"), and the copy is replaced at the next launch.

## Known gaps

- **Heuristic shell analysis.** Shell scripts that are run are read from disk, but a script in another language (`python script.py`, `make`, `npm run x`, a test runner that rewrites snapshots) can modify tests, workflows or kr's files without the command text showing it. Obfuscation the parser does not model (`printf` building a path, a refspec held in a variable such as `git push origin $b`, `cp -t`, `git apply` of a patch file, `git checkout <branch> -- .`, a script changed between the check and the run) can also get through. Only existing files are protected from shell redirects; a write to a not-yet-existing path in a `cd`-less relative form is allowed by design.
- **Bulk git operations.** `git checkout .`, `git stash`, `git reset --hard` and `git pull` can rewrite test files without naming them. Only named paths are checked.
- **Pushing around the command.** A push through another tool (a Python `dulwich` script, `curl` to the API) and `git remote set-url` followed by pushes are not covered. `HOME=` prefixes are only checked in front of `git`. Server-side branch protection is the only complete control for `main`, and the job's token can push to the fork's `main`.
- **Other tools.** Tools reached through `tool_call` or MCP servers were not tested; the hook treats any tool not in a read-only list that carries a path argument as a write, but MCP tools with a different argument shape would pass (unverified).
- **Test-file notion** is name-based. A test file with an unusual name is not recognised, and a non-test file under a directory named `test/` or `spec/` is blocked.
- **Self-protection.** `/app` and `/opt/kr` are root-owned and checked at build time, which is the hard control. `~/.kiro/agents` belongs to the agent user, so the guard's block on writes there (and the 0444 mode) is a heuristic: a command the guard cannot parse, or a script in another language, can still change it. Runtime state under `~/.kiro/sessions` and the other directories listed above stays writable because kiro-cli keeps conversations there.
- **Sub-agent registry.** The built-in `general-task-execution` is missing under `--agent kr-guard`, so the image ships an agent of that name with the same hook (`agents/general-task-execution.json`). Other built-in sub-agents are not guaranteed to be available.
- **Trust prompt.** Not tested without `--trust-workspace` for project-level agents; the global location avoids that question.
- **Performance.** Each tool call spawns bash and python3 (plus up to two `git` calls for pushes); not measured.
- **End-to-end tests are weak evidence per case.** A passing e2e case shows the file or remote was unchanged, which a model refusal would also produce. The hook cases (deterministic) and the sub-agent run, where the hook message itself appeared, show the guard firing.
- The `e2e` steering check only prints what the model answered; it is not a PASS/FAIL case, and needs a `~/.kiro/steering/zz-tmp*` codeword file to be meaningful.
