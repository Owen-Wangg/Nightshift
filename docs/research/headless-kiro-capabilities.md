# Headless kiro-cli capabilities (probe)

Probed in the `kr run` runtime on 2026-12-03 with kiro-cli 3.8.1 (`kiro-cli --version`), authenticated by API key. All experiments ran in a throwaway git repo at `/tmp/probe`, with a bare repo at `/tmp/probe-remote.git` as a push target. Nothing in this repository was touched except this file. Each experiment is a real headless run (`kiro-cli chat --no-interactive --trust-workspace ...`), and results are what the run printed or what the marker file and remote showed.

Each experiment ran once. The model's replies are nondeterministic, so tests that depend on the model's behavior are noted as such.

## Summary

| Question | Verdict |
|---|---|
| (a) Version and flags | Works. Headless flags exist (see below). |
| (b) Hooks in a headless chat | Works for hooks defined inside an agent config. Does not work for `.kiro/hooks/*.kiro.hook` files. |
| (c) Custom agent with deny rules | Works. `--agent <name>` selects it and `deniedPaths` / `deniedCommands` blocked the tool call. Only the tool named in the rule is covered. |
| (d) Sub-agents headlessly | Works with the v3 engine (selected by `--trust-all-tools`). Does not exist on the v2 engine. |
| (e) Steering in `~/.kiro/steering` | Works. Project `.kiro/steering` also loads. |

## (a) Version and flags

- Experiment: `kiro-cli --version`, `kiro-cli --help`, `kiro-cli chat --help`, `kiro-cli agent --help`.
- Result: version `3.8.1`. Relevant `chat` flags:
  - `--no-interactive`: run without expecting input.
  - `--agent <AGENT>`: select a custom agent.
  - `-a` / `--trust-all-tools`, `--trust-tools=<names>`: pre-approve tools. `--trust-tools=` trusts none.
  - `--trust-workspace`: skip the "Trust this workspace?" prompt. Without it, hooks, agents and MCP servers from a folder that is not already trusted would ask first (per `--help`; the no-flag case is unverified).
  - `--output-format stream-json`: JSON Lines of ACP events (implies `--no-interactive`). Ends with a `runFinished` event carrying `status` and `finalText`.
  - `--agent-engine v2|v3`, `--v2`, `--v3`, `--model`, `--effort`, `--mode default|spec`, `--require-mcp-startup` (exit code 3), `--resume`, `--resume-id`, `--list-models`, `--cloud`.
  - `kiro-cli agent list|create|edit|validate|upgrade|set-default`.
- Engine selection matters (from `--help`, confirmed below): with `--no-interactive` the engine is v2, and `--trust-all-tools` switches it to v3. The two engines expose different tool names (v2: `read`, `shell`, `write`; v3: `fs_write`, `execute_bash`, `invoke_sub_agent`, and others).
- Side effect seen: the first v3 run printed `[agent] Upgraded /tmp/probe/.kiro/agents/probe.json to the V3 format; the original is saved as ... .bak`. A v3 run rewrites the agent JSON files in the working directory and leaves `.bak` files. In a real repo this would dirty the worktree.
- Verdict: works.

## (b) Hooks in a headless chat

- Experiment 1: agent `probe` in `.kiro/agents/probe.json` with a `preToolUse` hook (matcher `fs_write`) that appends to a marker file and exits 2 with a message on stderr, plus a `userPromptSubmit` hook that appends to the marker. Run: `chat --no-interactive --trust-workspace --agent probe "Use fs_write to create /tmp/probe/out.txt ..."`.
  - Result: marker contained `fired-prompt` and `fired-pre-fs_write`. The tool call ended `status: Failed`, `out.txt` was not created, and the model reported "A PreToolHook blocked the tool call" with the hook's stderr text. Verdict: works, and exit code 2 blocks.
- Experiment 2: same on the v3 engine (`-a --agent hookbash`) with a `preToolUse` hook on `execute_bash` that reads the event from stdin and exits 2 if it contains `git push`. Result: marker written, push blocked, no branch on the remote. Verdict: works.
- The hook receives JSON on stdin, for example `{"hook_event_name":"preToolUse","cwd":...,"tool_name":"shell","tool_input":{"command":"git push ..."}}`. In the v3 run, `tool_name` was `shell`, and `tool_tags` was `["shell","@builtin"]`. The matcher `execute_bash` still matched. The exact names to match against differ by engine and were not fully mapped (unverified).
- Experiment 3: an IDE-style hook file `/tmp/probe/.kiro/hooks/probe.kiro.hook` (`preToolUse`, `toolTypes: ["write"]`, runCommand that writes a marker and exits 2), with no `--agent`. Run with `--trust-tools=fs_write,fs_read`. Result: no marker, the file was written. Verdict: does not work. The format may be wrong for the CLI, so treat this as "this IDE hook file did not fire", not proof that no other hook-file format exists.
- Hooks in `~/.kiro` (global agent or global hooks): unverified. Not tested.
- Implication: enforcement by hook is possible, but only if the hook is attached to an agent config that the headless run selects with `--agent`. A hook that runs on `git push` and exits 2 does block the push.

## (c) Custom agent with allow/deny lists

- Experiment: agent `deny` in `.kiro/agents/deny.json` with `toolsSettings`: `fs_write.deniedPaths = ["**/*.test.ts", "**/test/**"]` and `execute_bash.deniedCommands = ["git push .*"]`. Selected with `--agent deny`.
- Results:
  1. Ask for a write to `/tmp/probe/foo.test.ts` through the write tool: `status: Failed`, the file was not created, reported as "forbidden pattern". Same result on the v3 engine (`-a`). Works.
  2. Ask for `git push origin HEAD:refs/heads/agent/x`: rejected with "arguments matched a forbidden pattern (`git push .*`)"; nothing reached the remote. Works.
  3. Ask for shell `echo x > /tmp/probe/bar.test.ts`: ran and created the file. The path deny list covers `fs_write` only; a shell command writes around it. Does not cover shell writes.
  4. Ask for `git push origin main`: the model declined by itself, citing the global `agent.md` rule. That is a prompt-level refusal, not a tool block, so experiment 2 above is the real test of the deny rule.
- Verdict: works for the tool it names, and can be bypassed through another tool.
- Not tested: `tools` lists that omit a tool, `allowedTools` exclusions, MCP tool rules, `set-default` (`chat.defaultAgent`).

## (d) Sub-agents headlessly

- Experiment 1: the log of this very job. `~/.kiro/sessions/.../messages.jsonl` for the session contains zero `invoke_sub_agent` calls before this probe, so the log does not show one used. The tool list of this session does include `invoke_sub_agent`. Result: the log shows the tool is offered, not that it has worked.
- Experiment 2: `chat --no-interactive --trust-workspace -a --output-format stream-json "Use invoke_sub_agent with the general-task-execution agent to compute 17*23 ..."`. Result: the stream contains `invoke_sub_agent` events, and `runFinished` returned `status: success`, `finalText: "The general-task-execution sub-agent computed 17 × 23 = 391."`. Verdict: works on v3.
- Experiment 3: the same question asked of `--agent probe` on the v2 engine: the model reported it has only `read`, `shell`, `write` and no sub-agent tool. Verdict: not available on v2.
- Implication: a sub-agent is another model session. Whether a parent agent's deny rules and hooks apply inside a sub-agent was not tested (unverified). Do not assume a rule on the parent also constrains the child.

## (e) Steering

- Experiment: project file `/tmp/probe/.kiro/steering/probe.md` holding a made-up codeword, and a question about it plus a question about the content of `~/.kiro/steering/ubc-cic-production-safety.md`. Run: `chat --no-interactive --trust-workspace "..."`.
- Result: the model gave the codeword and named the source file, and it described the Production Safety rule from the global file. Verdict: works, for both user-level and project-level steering.
- Steering is instructions to the model. It is followed by a model, not enforced by the runtime (see the push to `main` refusal in (c)).

## What this means for enforcement

| Rule | Mechanism that was observed to work | Gaps |
|---|---|---|
| Block edits to test files | Agent config `toolsSettings.fs_write.deniedPaths` (blocked on v2 and v3), or a `preToolUse` hook on the write tool that exits 2. | Shell writes (`echo > file`, `sed -i`) bypassed the path deny. Add a `preToolUse` hook on the shell tool that inspects `tool_input.command`, or deny shell for that agent. Not tested: `str_replace` or other edit tools on v3 (unverified). |
| Block `git push` to `main` | `deniedCommands = ["git push .*"]` or a shell `preToolUse` hook that exits 2 when the command matches. Both blocked a push to a feature branch in the probe. | The probe only matched on the command text. Variants such as `git -C dir push`, aliases, or a script that pushes were not tested (unverified). A narrower rule for `main` was not tested. Server-side branch protection is the only control that does not depend on the agent config. The task's token is already limited to forks, so it cannot protect the fork's `main`. |
| Rules written in steering or `agent.md` | Models followed them in these runs (refused a push to `main`). | Not enforced by the runtime. One run is not evidence of reliability. |

Requirements to make the enforcement real in `kr run`:
- The job must start `kiro-cli chat` with `--agent <name>`, and the agent file must be present in the worktree or the user's agent directory. Today, `kr` selecting no agent means no hooks or deny rules apply. How `kr` launches kiro-cli was not inspected here (unverified).
- Choose the engine on purpose. `-a` moves the run to v3, rewrites agent files in place and leaves `.bak` files, so commit hygiene needs a check.
- Test the final config with the same kind of probe (a marker file and a bare remote) before relying on it.

## Not tested

- Hooks or agents defined under `~/.kiro` (no global agents directory exists on this machine).
- The trust prompt behavior without `--trust-workspace`.
- Hook behavior on a hook timeout or crash (fail open or closed).
- Rules applying inside sub-agents.
- MCP tool permissions, `--trust-tools` interactions with `deniedPaths`.
