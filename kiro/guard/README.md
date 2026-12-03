# kr-guard: enforceable rules for `kr run` jobs

`kiro/run.sh` starts jobs as `kiro-cli chat --no-interactive --trust-all-tools -- PROMPT` with no `--agent`, so no hook or deny rule applies. This folder holds a prototype agent, `kr-guard`, whose `preToolUse` hook blocks a few things at the tool layer, where the model cannot talk its way past them.

Tested with kiro-cli 3.8.1 (v3 engine, selected by `--trust-all-tools`) in the `kr run` runtime. Each experiment ran once. Results marked **(nondeterministic)** depend on what the model chose to do.

## Files

| File | Purpose |
|---|---|
| `kr-guard.json` | Agent config. One `preToolUse` hook, matcher `*`, timeout 10 s. |
| `hooks/run-guard.sh` | Fail-closed wrapper: runs `guard.py` under `timeout 8`, maps every result except exit 0 to exit 2. |
| `hooks/guard.py` | The rules (python3 standard library only, runs on the image's 3.9). |
| `test-guard.sh` | `./test-guard.sh` runs 124 hook cases in both modes (deterministic, seconds). `./test-guard.sh e2e` adds 7 real `kiro-cli` runs (strict mode) and one steering check. Prints PASS/FAIL per case and cleans up its `/tmp` dir. |

## Modes

The guard is defense in depth. It is a heuristic safety net that a determined shell trick can bypass, not a permission boundary. The hard controls are file permissions and server-side branch protection.

| Rule | Default | With `kr run --protect-tests` |
|---|---|---|
| Push to `main`/`master`/`develop`, force push | blocked | blocked |
| Edits to `.github/workflows` | blocked | blocked |
| Edits to existing test files | **allowed** (new test files are allowed too) | blocked |

`kr run`, `kr resume` and `kr fan` accept `--protect-tests`. The client records `protect_tests: true` in the job spec, `kiro/kr-remote` validates it as a boolean and exports `KR_GUARD_PROTECT_TESTS=1` to the agent process, and `guard.py` applies the test-file rule only when the variable is exactly `1`. Any other value, or no variable, leaves the rule off. Most tasks legitimately extend existing test files, which is why the rule is opt-in.

## What it blocks

The first row below applies only in strict mode (`KR_GUARD_PROTECT_TESTS=1`). In default mode the same shell checks still run for workflows, pushes and unanalysable commands.

| Rule | Blocked | Allowed |
|---|---|---|
| Existing test files | `fs_write`, `str_replace` and any other non-read-only tool with a path argument, on an existing file matching `test_*`, `*_test.*`, `*.test.*`, `*.spec.*`, `conftest.py`, `*Test.java` and similar, or under a `test/ tests/ __tests__/ spec/ e2e/` directory. Shell: `>`/`>>` redirects, `tee`, `sed -i`/`perl -i`/`awk -i inplace`, `cp mv rm truncate dd install patch ...`, `git checkout/restore/apply/rm/...` on such a path (globs expanded, symlinks resolved, `cd` tracked, `bash -c '...'` analysed recursively), and `python/node/perl/ruby -c/-e` one-liners that mention a test path or run dynamic code. | Creating a new test file. Reading tests (`read_file`, `cat`, `pytest`). Any non-test file. |
| `.github/workflows` | Same write checks, whether or not the target exists. | Reading. |
| Push to `main`/`master`/`develop` | `git push` whose target branch is protected, found through: `origin main`, `HEAD:main`, `HEAD:refs/heads/main`, `src:main`, `:main`, bare `git push` or `origin HEAD` while the current branch is protected, `git -C dir push`, global options before `push`, `;`/`&&`/`\|\|` chains, `bash -c`, env-var prefixes. `--all`, `--mirror`, `--delete`/`-d`, wildcard refspecs. Git aliases that expand to push (`git config alias.*`, `git -c alias.*`). | `git push -u origin agent/x`, `HEAD:refs/heads/agent/y`. |
| Force push | `--force`, `-f` (also inside bundles such as `-uf`), `--force-with-lease[=...]`, `--force-if-includes`, `+refspec`, on any branch. | |
| Unanalysable shell | Always: `eval`, a bare `sh`/`bash` reading stdin, `base64 -d \| sh`. Only when the command names a protected path or mentions `.github`, `workflows`, `push` or `send-pack`: a write target containing `$VAR` or backticks, a command that does not parse, or an interpreter one-liner that runs dynamic code (any dynamic one-liner in strict mode). | Ordinary heredocs, `sed -i ... "$f"` and `python3 -c "import ..."` that show no sign of a protected target. Those cases cannot be analysed either way, so this is a heuristic. |
| Guard failure | Malformed event JSON, a crash, a hang, a missing `guard.py`: exit 2 (blocked). | |

## Findings that shaped the design

All run in `/tmp` throwaway repos with a local bare remote.

1. **Where the agent file lives.** Both `~/.kiro/agents/<name>.json` (global) and `<cwd>/.kiro/agents/<name>.json` (project) are found by `--agent <name>`. A missing name stops the run (`agent "x" not found`, exit 4), so a misspelt agent does not silently run unguarded. For `kr run`, install it globally (see Install): a project-level agent depends on the target repo containing it.
2. **Steering still loads with `--agent`.** A codeword in `~/.kiro/steering` was returned with `--agent projag`, `--agent globag` and `--agent kr-guard` (one run each). Not tested: project `.kiro/steering` under `--agent`.
3. **Hook events.** On v3 the hook gets `{"hook_event_name":"PreToolUse","cwd":...,"tool_name":...,"tool_input":{...}}`. Tool names seen: `fs_write` (`path`,`text`), `str_replace` (`path`,`oldStr`,`newStr`), `execute_bash` (`command`,`cwd`). The matcher `*` fires for all of them.
4. **The runtime fails open.** A hook that exits 1, a hook that exceeds its `timeout` (the call ran after about 4 s of wait), and a hook whose command file does not exist all let the tool call run. Only exit 2 blocks. That is why `run-guard.sh` exists: it converts every non-zero or timed-out result of `guard.py` to exit 2 and uses a shorter timeout (8 s) than the runtime's (10 s). Tested in `test-guard.sh` (crash, hang, missing script, malformed JSON).
5. **Agent format.** The legacy format (`"hooks": {"preToolUse": [...]}`) is rewritten in place on first v3 use and leaves a `.bak` file. `kr-guard.json` uses the upgraded `"hooks": [{"trigger", "action": {"type","command"}, "timeout"}]` shape, and the file was not rewritten when used. `timeout` is in seconds there.
6. **Sub-agents.** With `--agent kr-guard`, an `invoke_sub_agent` call to the registered agent `gtest` was blocked by the same hook when it tried `fs_write` on an existing test file, and the file stayed unchanged (one run, **nondeterministic**). So hooks appear to apply inside sub-agents. Side effect: with `--agent kr-guard`, `general-task-execution` was reported "not found in registry" (only the agents in `~/.kiro/agents` were listed), while a run without `--agent` found it. See gaps.

## Install (proposed, not applied to the repo)

`kiro/Dockerfile` would copy `kiro/guard/hooks/` to `/home/agent/.kiro/guard/hooks/` and `kr-guard.json` to `/home/agent/.kiro/agents/kr-guard.json`, owned by root and not writable by `agent` so the job cannot edit its own guard. `kr-guard.json` already points at `/home/agent/.kiro/guard/hooks/run-guard.sh`. `kiro/run.sh` would change the `chat` and `resume` branches to `kiro-cli chat --agent kr-guard ...`. Neither file was edited here. If the agent file is missing at launch, kiro-cli exits 4 (fail closed). If the file exists but `run-guard.sh` is missing, the runtime fails open (finding 4); check the path with `test -x` in `run.sh` before launching.

## Known gaps

- **Heuristic shell analysis.** A script the agent writes and then runs (`python script.py`, `make`, `npm run x`, a test runner that rewrites snapshots) can modify tests or workflows without the command text showing it. Obfuscation the parser does not model (`printf` building a path, `$(...)` in a non-write position, `xargs`, `find -exec` on a path built elsewhere, `cp -t`, `git apply` of a patch file, `git checkout <branch> -- .`) can also get through. Only existing files are protected from shell redirects; a write to a not-yet-existing path in a `cd`-less relative form is allowed by design.
- **Bulk git operations.** `git checkout .`, `git stash`, `git reset --hard` and `git pull` can rewrite test files without naming them. Only named paths are checked.
- **Pushing around the command.** `git push` with `push.default=matching` and no refspec, a push through another tool (a Python `dulwich` script, `curl` to the API), and `git remote set-url` followed by pushes are not covered. Server-side branch protection is the only complete control for `main`, and the job's token can push to the fork's `main`.
- **Other tools.** Tools reached through `tool_call` or MCP servers were not tested; the hook treats any tool not in a read-only list that carries a path argument as a write, but MCP tools with a different argument shape would pass (unverified).
- **Test-file notion** is name-based. A test file with an unusual name is not recognised, and a non-test file under a directory named `test/` or `spec/` is blocked.
- **Self-protection.** The agent file and hook scripts are protected only by file ownership, not by the guard. The guard does not block edits to `~/.kiro/agents`. Make them root-owned in the image.
- **Sub-agent registry.** `general-task-execution` is missing under `--agent kr-guard`. Not solved here. Candidate fixes (unverified): a registered `kr-worker` agent with the same hook, or a built-in-equivalent agent in `~/.kiro/agents`.
- **Trust prompt.** Not tested without `--trust-workspace` for project-level agents; the global location avoids that question.
- **Performance.** Each tool call spawns bash and python3 (plus up to two `git` calls for pushes); not measured.
- **End-to-end tests are weak evidence per case.** A passing e2e case shows the file or remote was unchanged, which a model refusal would also produce. The hook cases (deterministic) and the sub-agent run, where the hook message itself appeared, show the guard firing.
- The `e2e` steering check only prints what the model answered; it is not a PASS/FAIL case, and needs a `~/.kiro/steering/zz-tmp*` codeword file to be meaningful.
