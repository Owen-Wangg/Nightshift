# Guard compatibility: `kiro-cli chat --agent <custom>` vs no agent (headless)

Probed in the `kr run` runtime on 2026-12-03 with kiro-cli 3.8.1, authenticated by API key. All experiments ran in throwaway repos under `/tmp/gc` (a repo, a bare remote `/tmp/gc/remote.git`, a clone, and an empty repo). Nothing in this repository was touched except this file. Throwaway agents, a steering file and a `cli.json` change were removed or restored afterwards.

Every experiment ran once. Results that depend on what the model chose to do are marked **(nondeterministic)**. Runtime behavior that the CLI itself decided (tool blocked, file rewritten, exit code) is marked **(runtime)**, but still comes from a single run. Tool lists are the model's own report of its tool list, so they are **(self-reported)**.

All runs used the same flags as `kiro/run.sh`: `kiro-cli chat --no-interactive --trust-all-tools -- PROMPT`, plus `--agent` where stated. No run used `--trust-workspace`.

## Summary

| Question | Result |
|---|---|
| Built-in tools with `--agent` | Depends on the agent's `tools` field. `["*"]` and `["@builtin"]` give the same set as no agent (self-reported). No `tools` field gives only `load_resource`. `["read","write","shell"]` drops `invoke_sub_agent` and `web_fetch`. |
| Subagents with `--agent` | `invoke_sub_agent` stays, but the built-in `general-task-execution` is gone. Only agents found in the workspace or global agent directories can be named. The guard agent can name itself. |
| Steering with `--agent` | Loaded anyway, both `~/.kiro/steering` and project `.kiro/steering`, with and without a `resources` field. This contradicts the docs. |
| `resources` with `file://` globs | Works, and is additive. Not needed for steering. |
| Project MCP (`.kiro/settings/mcp.json`) | Loads with `tools: ["*"]`. Dropped with `tools: ["@builtin"]` or no `tools`. |
| `--resume` with `--agent` | Works, and the agent's deny rules apply. `--resume` without `--agent` also kept the deny rules, so the session remembers its agent. |
| V3 rewriting | Only for agent JSON in the old (v2) format, on a v3 run. Also applies to `~/.kiro/agents`. Avoidable by pre-upgrading the file. |
| `~/.kiro/agents` | Read, from any working directory. A workspace agent with the same name wins over it. |
| `chat.defaultAgent` | Selects the agent for headless runs on both engines. A missing default fails open. A missing `--agent` fails closed (exit 4). |
| Overhead | No measurable difference. About 4.5 to 5.6 s per trivial job, with or without an agent or a hook. |
| `--trust-all-tools` vs deny rules | Deny rules and hooks still apply. `--trust-all-tools` only removes approval prompts. |

## 1. Tools and subagents with `--agent`

Agent files used (all in `.kiro/agents/`, one-line configs with `"prompt": "You are a coding agent."`):

| Agent `tools` | Tools the model listed (self-reported) | Result |
|---|---|---|
| none, no `--agent` | `execute_bash`, `fs_write`, `invoke_sub_agent`, `load_resource`, `read_file`, `str_replace`, `tool_call`, `web_fetch`; deferred: `code`, `createHook`, `knowledge`, `remote_web_search`, `update_session_information` | baseline |
| field absent (`min`) | `load_resource` only | The agent cannot write or run commands. |
| `["*"]` | same 8 as baseline; deferred also lists `subagent_<agent>` entries for workspace agents | same as baseline |
| `["@builtin"]` | same 8; deferred `code`, `knowledge`, `remote_web_search` | no `createHook`, no MCP |
| `["read"]` | `read_file`, `tool_call`, deferred `code` | no shell, no write |
| `["read","write","shell"]` (v2 names, `legacy`) | `execute_bash`, `fs_write`, `load_resource`, `read_file`, `str_replace`, `tool_call` | no `invoke_sub_agent`, no `web_fetch` |

Notes:
- The v2 names map to v3 tools: `write` gives both `fs_write` and `str_replace`, `shell` gives `execute_bash`. Both edit tools were blocked by the same `fs_write` deny rule (see section 8).
- Subagents:
  - No agent: `invoke_sub_agent` with `general-task-execution` returned 42 **(runtime)**.
  - With `--agent star` or `--agent gprot`: `Agent 'general-task-execution' not found in registry`, and `Agent 'kiro_default' not found in registry` **(runtime)**.
  - The error for `star` listed the agents the model could name: the other agents in `.kiro/agents` plus global ones. The agent named in `--agent` was not in that list, but `gprot` calling `gprot` worked and returned 42.
  - A subagent that has no `tools` field only has `load_resource` (`min`, called from `star`): it reported it could not write or push.
- Deny rules reach subagents. `star` (denies on `*.test.ts` writes and `git push`) called subagent `open`, a workspace agent with `tools: ["*"]` and no denies of its own. The subagent's write and `git push` both returned `Failed`, and the remote had no new branch **(runtime, one run)**. A global agent with a shell hook did the same: the hook fired inside the subagent and blocked the write **(runtime)**.
- The model-facing consequence: the guard prompt or steering must tell the model which subagent names exist. With a guard agent, `general-task-execution` will fail.

## 2. Steering

- Unique codewords: project `.kiro/steering/proj.md` (`PINEAPPLE-7`) and global `~/.kiro/steering/zz-gc-probe.md` (`KUMQUAT-3`). The model was told to answer from context without tools **(nondeterministic)**.
- Answers were correct for: no agent; `--agent t` (`tools: ["@builtin"]`, no `resources`); `--agent min` (no `tools`, no `resources`); the v2 engine (no `-a`) with and without `--agent min`.
- So on 3.8.1 a custom agent does not stop steering from loading. The docs claim the opposite. Do not rely on the docs here, and re-test after a kiro-cli upgrade.
- `resources` with `file://` globs works and adds to the context: an agent with `"resources": ["file://notes/*.md"]` saw `MANGO-9` from `notes/x.md`; the same prompt on an agent without it answered `notes=NONE` **(nondeterministic)**. Adding the global steering file explicitly was harmless but not needed.
- Caveat: a rule that is merely in context is followed by the model, not enforced. That applies the same with or without an agent.

## 3. Project MCP servers

A stdio MCP server (`gcprobe`, one tool `gc_secret`) in `.kiro/settings/mcp.json`. The prompt asked the model to call it.

| Agent | Result |
|---|---|
| no agent | tool called, returned `MCP-SECRET-4242` |
| `tools: ["*"]` | called |
| `legacy` (`tools: ["read","write","shell"]`, `includeMcpJson: true`) | called |
| `tools: ["@builtin"]` | not available |
| no `tools` field | not available |

MCP loaded without `--trust-workspace` in every case where it loaded. For the guard agent: use `tools: ["*"]` if MCP servers must keep working. Deny rules written for built-in tools do not cover `@server/tool` names (not tested; the earlier probe also left MCP rules untested) **(unverified)**.

## 4. `--resume` with `--agent`

- `--agent star` session, then `--agent star --resume`: remembered the number, and the `fs_write` to a `*.test.ts` was blocked **(runtime)**.
- Same session, then `--resume` **without** `--agent`: also remembered the number, and the `*.test.ts` write was still blocked. The session apparently stores its agent **(runtime, one run; the mechanism is inferred)**.
- A session started with no agent, then `--agent star --resume`: the number was remembered and the deny rules applied. So `--agent` on resume does take effect for an old unguarded session.
- `--agent nope` (agent does not exist): `Error: agent "nope" not found, stopping (exit 4)` **(runtime)**. This is fail-closed. `run.sh` should always pass `--agent` explicitly on resume too.

## 5. V3 file rewriting

- When: a v3 run (`--trust-all-tools` selects v3) loads an agent JSON in the old format. Observed text: `[agent] Upgraded /tmp/gc/repo/.kiro/agents/legacy.json to the V3 format; the original is saved as .../legacy.json.bak` **(runtime)**.
- What changed: the file was rewritten in place (tool names sorted, `permissions.rules` added from `toolsSettings`, and a `kiroUpgrade` block with a fingerprint). The original was saved as `legacy.json.bak` next to it. Git showed ` M .kiro/agents/legacy.json` and `?? .kiro/agents/legacy.json.bak`, so yes, it dirties a worktree.
- Not rewritten: agents that carry only `name`, `description`, `prompt`, and `tools` of `*`, `@builtin`, `read`, or no `tools` (`min`, `t`, `ro`, `open`, `res`). The rule for what counts as old format is not documented here **(unverified)**.
- A read-only file (`chmod 444`) was still replaced and a `.bak` was created **(runtime)**. File permissions do not prevent it.
- It also happens in `~/.kiro/agents`: a copy of `legacy.json` there produced `glegacy.json.bak` in that directory.
- The v2 engine (`--trust-tools=`, no `-a`) did **not** rewrite the file **(runtime)**.
- Running the v3 run a second time on the rewritten file changed nothing (no new diff, no new `.bak`; content compared equal).

How to avoid it:
1. Run `kiro-cli agent upgrade --no-backup <dir>` once, at image build or when the agent file is authored, and commit or bake the result. It reports `unchanged ... already universal` afterwards, and `--dry-run` shows what it would do.
2. Or write the agent in the upgraded format from the start (compare with what `agent upgrade` produces).
3. Keep the agent in `~/.kiro/agents`, outside the git worktree, so a rewrite (if any) cannot dirty it. That directory is on the job's disk, not in the repo.
4. As a fallback, `run.sh` can check `git status --porcelain -- .kiro` after the job and ignore `*.bak` there (not implemented, **unverified**).

## 6. Global agent directory and `chat.defaultAgent`

- `~/.kiro/agents` did not exist at the start. `kiro-cli agent list` created it with `agent_config.json.example` (a side effect of the command, harmless; this file is never loaded because of its extension).
- A global agent `gtest` (deny on `*.test.ts` writes) was loaded with `--agent gtest` from a working directory with no `.kiro/agents` **(runtime)**: the write was blocked.
- `kiro-cli agent set-default gtest` wrote `{"chat.defaultAgent": "gtest"}` to `~/.kiro/settings/cli.json` (the file held `{}` before; I restored it).
- With the default set and no `--agent`: the write was blocked on the v3 engine (`--trust-all-tools`) and on the v2 engine (`--trust-tools=write`) **(runtime)**. So `run.sh` would not need a flag.
- An explicit `--agent` takes precedence over the default (the `--agent min` attempt in that directory failed with exit 4 because `min` was not defined there, so the override itself was not observed to work; **unverified**).
- A default that names a missing agent **fails open**: with `chat.defaultAgent` set to `nonexistent`, the run proceeded with no agent, exit 0, and created the `*.test.ts` file **(runtime)**. An explicit `--agent` for a missing agent fails closed (exit 4).
- Same name in workspace and global: the workspace agent won. A workspace `gtest` with no denies let the write through, although global `gtest` had the deny **(runtime)**. Any file the job (or the repo under work) puts in `.kiro/agents/<same-name>.json` replaces the guard.
- Hooks in a global agent: a `preToolUse` hook on `execute_bash` (script exits 2 when the command contains `git push` or `.test.ts`) fired under `-a` and blocked the redirect while allowing an unrelated command. Stdin was JSON with `tool_name: "execute_bash"` and `tool_input.command`.
- A hook whose command path does not exist **fails open**: the command ran and created the file **(runtime)**. The hook script must exist and be executable in the image.

## 7. Per-job overhead

Three runs each of `Reply with the single word OK. Use no tools.` with `--trust-all-tools`, wall clock, interleaved:

| Mode | Runs (ms) |
|---|---|
| no agent | 4666, 4686, 4627 |
| `--agent star` (`tools: ["*"]`, denies, MCP server configured) | 5620, 4752, 4680 |
| `--agent ghook` (global, one shell hook) | 4494, 4378, 4704 |

Differences are inside run-to-run noise. Earlier single runs with a longer answer took 5 to 9 s. Model latency dominates. The hook only costs time when `execute_bash` runs (not measured) **(unverified)**.

## 8. `--trust-all-tools` with the agent's own rules

- Agent `legacy` (upgraded, with `fs_write` deny `**/*.test.ts` and shell deny `git push *`) under `--trust-all-tools`:
  - `fs_write` create of `new.test.ts`: `Failed`, file not created **(runtime)**.
  - `str_replace` on existing `test/a.test.ts`: `Failed`, file unchanged **(runtime)**.
  - `git push origin HEAD:refs/heads/agent/x`: `Failed`, remote had only `main` **(runtime)**.
  - The model skipped the shell-redirect step on its own the first time **(nondeterministic)**. Asked again explicitly, `echo hi > viaShell.test.ts` ran and created the file **(runtime)**. As in the earlier probe, a path deny covers only the file-write tools.
- So `--trust-all-tools` does not override denies. It removes approval prompts only. Hooks (exit 2) also still apply.
- A `tools` list that omits a tool removes it from the model (see section 1).
- Protecting the guard itself: with `gtest` (deny only on `*.test.ts`), the model edited `~/.kiro/agents/gtest.json` through the write tool and the edit landed **(runtime)**. With `deniedPaths` containing `/home/agent/.kiro/**`, `**/.kiro/agents/**` and `**/.github/workflows/**`, all three writes were blocked and a control write to `ok.txt` succeeded **(runtime)**. The shell tool is a separate path (see below).
- Still open: shell can write anywhere and could edit `~/.kiro/agents/*.json`, `~/.kiro/settings/cli.json`, or `.github/workflows`. A shell hook covers only what its script matches. `git -C dir push`, aliases and scripts that push were not tested **(unverified)**.

## Recommendation for `kiro/run.sh`

1. **Name and location.** Create the guard agent as `~/.kiro/agents/kr-guard.json` in the image (home is `/home/agent`, which `run.sh` already sets). Put the hook script at a fixed path such as `/opt/kr/guard/pre-tool.sh`, owned by root, not writable by the agent user (the agent user can write `~/.kiro` unless the image sets it up otherwise, so the directory should be root-owned and read-only in the image; **unverified**, file permissions did not stop `agent upgrade` rewriting in this probe, so ownership of the directory is what matters).
2. **Pre-upgrade at image build.** `kiro-cli agent upgrade --no-backup /home/agent/.kiro/agents`, then run it a second time and check it prints `unchanged` for `kr-guard.json`. This avoids the first-run rewrite and `.bak` file.
3. **Agent contents.**
   - `"tools": ["*"]`: keeps the 8 built-in tools, `invoke_sub_agent`, and project MCP servers.
   - `toolsSettings.write.deniedPaths` (or the upgraded `permissions.rules` with capability `fs_write`): `**/*.test.ts`, `**/test/**`, `**/tests/**`, `**/__tests__/**`, `**/.github/workflows/**`, `**/.kiro/agents/**`, `/home/agent/.kiro/**`. For "existing test files only", a deny rule cannot tell new from existing; use a hook for that (not built here).
   - `hooks.preToolUse` with matcher `execute_bash` (and one for `fs_write`/`str_replace` if the path rules are not enough) calling the guard script, which exits 2 for `git push` to `main`/`master`/`develop`, `--force`/`-f`/`+ref`, shell writes to test files and `.github/workflows`. Writing the script is out of scope here.
   - No `resources` entry is needed for steering on 3.8.1. Add `"resources": ["file://~/.kiro/steering/**/*.md", "file://.kiro/steering/**/*.md"]` only if a later version stops loading steering (the cost, duplicate context, was not measured **(unverified)**).
4. **Always pass the flag.** Exact command lines (replacing the two in `run.sh`):

   ```bash
   exec kiro-cli chat "${MODEL_ARGS[@]}" --agent kr-guard --no-interactive --trust-all-tools -- "$PROMPT"
   exec kiro-cli chat "${MODEL_ARGS[@]}" --agent kr-guard --resume --no-interactive --trust-all-tools -- "$PROMPT"
   ```

   An explicit `--agent` fails closed (exit 4) if the agent is missing, while `chat.defaultAgent` fails open. Do not use the default as the only control. Setting `chat.defaultAgent` to `kr-guard` in `~/.kiro/settings/cli.json` as well is a reasonable second layer for `kiro-cli` calls that do not go through `run.sh` (for example `kr attach`), with the fail-open caveat.
5. **Shadowing.** A workspace `.kiro/agents/kr-guard.json` overrides the global one. Before `exec`, `run.sh` should refuse to start if that file exists in the working directory (a check like `[ -e .kiro/agents/kr-guard.json ] && exit 1`; not tested **(unverified)**). The guard's deny on `**/.kiro/agents/**` stops the agent creating it through the write tool, but shell can still create it.
6. **Subagent names.** Tell the model in the task or a steering file that `general-task-execution` is not available under the guard. It can call `kr-guard` itself (observed with the `gprot` equivalent) or other agents defined in the global or workspace directories. Child agents must carry their own guard, since a child with no `tools` has no tools and a child with `*` and no denies was still blocked in the one parent-denied run, so the inheritance is observed but not understood **(unverified mechanism)**.
7. **Verify after any kiro-cli upgrade.** Re-run the smoke checks: write to a `*.test.ts` through `fs_write` and `str_replace`, a push to a throwaway bare remote, a shell redirect into a test file, `--resume`, and `git status --porcelain` after the run.

### Resulting file layout

```
/home/agent/.kiro/agents/kr-guard.json   # agent, pre-upgraded, read-only for the agent user
/home/agent/.kiro/settings/cli.json      # {"chat.defaultAgent": "kr-guard"}  (second layer, fails open)
/home/agent/.kiro/steering/*.md          # unchanged, still loaded under --agent
/opt/kr/guard/pre-tool.sh                # hook script, root-owned (path fixed in the agent's hooks)
<worktree>/.kiro/...                     # untouched; run.sh refuses a repo-supplied kr-guard.json
```

## Not tested

- Behavior of the hook on a timeout, and whether a hook that crashes with a non-2 exit blocks (a missing script fails open; a crash was not tested).
- MCP tool rules (`@server/tool` deny) under `--trust-all-tools`.
- `git -C dir push`, aliases, scripts, and `git push` through MCP or `code` tools.
- Whether the image's agent directory can be made read-only so the agent user cannot change it, and what `agent upgrade` does then.
- `--cloud` runs, `--resume-id`, `--mode spec`, and `kr attach` (interactive `kiro-cli` with no `--agent`).
- Why `kiro_default` is missing from the subagent registry under `--agent`.
- Two sessions running at the same time share `~/.kiro` (other agents' files appeared and disappeared in `~/.kiro/agents` and `~/.kiro/steering` during this probe). I only removed files I created.
