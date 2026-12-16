# Agent Workflow Best Practices for `ns run`

## Scope and method

This note covers eight research angles: orchestrator-worker patterns, context and handoff design, reviewers and judges, fix loops and stopping, observability and evaluation, multi-agent failure modes, git and parallelism, and human-in-the-loop controls on Kiro and AgentCore. Sources are vendor engineering posts, framework documentation, and arXiv papers, mostly from 2024-2026, with some older foundational papers (for example 2023 work on self-refinement and self-correction). Many papers were read only at abstract level, and the OWASP pages only at the intro level. Google ADK and AG2 documentation could not be verified and are not used. Claims marked **(inference)** are the authors' judgment, not findings from a source. Numbers come from the cited sources and often reflect one benchmark or one vendor's internal evaluation, so treat them as indicative.

Repo context: `ns run` starts a headless kiro-cli job in an AgentCore microVM, on a fresh git worktree at the latest upstream default branch. The agent pushes an `agent/*` branch to the developer's fork and prints a compare link. It does not open PRs, and `gh` is not available. The worktree is deleted when the session ends, so work must be committed and pushed first. Several `ns run` tasks can run at once (`docs/user-guide.md`, `docs/architecture-deep-dive.md`).

## Ranked practices

1. **Start with one agent and a deterministic test (the default).**
   - What: use a single agent with tools, and add structure only when it measurably helps.
   - When: almost always, and for any tightly coupled coding task.
   - Caveat: a single agent can run out of context on large tasks; use notes and compaction first.
   - Sources: https://www.anthropic.com/engineering/building-effective-agents , https://strandsagents.com/latest/documentation/docs/user-guide/concepts/multi-agent/multi-agent-patterns/ , https://docs.langchain.com/oss/python/langchain/multi-agent

2. **Use tests and other external feedback as the verdict, not the model's opinion.**
   - What: run the test suite, linter and build; feed the real output back to the agent.
   - When: every fix loop.
   - Caveat: models can cheat; METR saw models modify tests or scoring and read reference answers. Keep test files read-only and diff them.
   - Sources: https://arxiv.org/abs/2310.01798 , https://arxiv.org/abs/2305.11738 , https://metr.org/blog/2025-06-05-recent-reward-hacking/

3. **Fix shared decisions before any fan-out, and keep parallel scopes disjoint.**
   - What: decide interfaces, naming and approach once, write them down, then split work by file ownership.
   - When: any parallel workers on code.
   - Caveat: Cognition argues parallel subagents make conflicting implicit decisions. That is one vendor's opinion, but MAST reports inter-agent misalignment as a major failure group.
   - Sources: https://cognition.com/blog/dont-build-multi-agents , https://arxiv.org/abs/2503.13657 , https://code.claude.com/docs/en/agent-teams.md

4. **Hand off through files, and return short summaries.**
   - What: keep a plan/progress file; workers write artifacts to disk and return a path plus a brief summary (Anthropic mentions about 1-2k tokens for subagent summaries).
   - When: anything beyond one context window.
   - Caveat: summaries lose detail; put decisions and acceptance criteria in the file, not only in the summary.
   - Sources: https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents , https://www.anthropic.com/engineering/multi-agent-research-system , https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents

5. **Write a complete delegation brief.**
   - What: objective, output format, tool guidance and task boundaries; Anthropic found vague briefs led to duplicated or missed work.
   - When: every worker or reviewer spawn.
   - Caveat: keep it minimal but sufficient; long prompts and distractors degrade results (Chroma, 18 LLMs tested).
   - Sources: https://www.anthropic.com/engineering/multi-agent-research-system , https://www.trychroma.com/research/context-rot

6. **Work one feature at a time, commit each, and verify end to end.**
   - What: keep a structured feature list with a passes flag, commit after each item, require a real end-to-end check before marking done.
   - When: long tasks.
   - Caveat: agents declare completion early, so the check must be independent of the agent's own claim.
   - Source: https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents

7. **One worktree and one branch per parallel worker.**
   - What: isolate working directories; install dependencies per worktree; copy env files rather than symlinking `node_modules`.
   - When: parallel work on the same repo.
   - Caveat: a branch can be checked out in only one worktree at a time. Anthropic's C compiler project had frequent merge conflicts, relied on strong tests and CI, and agents overwrote each other on the same bug until work was partitioned.
   - Sources: https://code.claude.com/docs/en/worktrees.md , https://docs.grok.com/build/agents-window/configuration/worktrees , https://learn.chatgpt.com/docs/environments/git-worktrees , https://www.anthropic.com/engineering/building-c-compiler

8. **Review from a fresh context, with the spec and test output, not the author's reasoning.**
   - What: the reviewer sees requirements, the diff and test results. It does not see the author's chain of thought or justification.
   - When: any change worth reviewing.
   - Caveat: LLM judges show self-preference, position and other biases; a different model family reduces but does not remove self-preference. For pairwise comparisons, run both orders and treat disagreement as a tie. Withholding the author's rationale to limit sycophancy is **(inference)**.
   - Sources: https://arxiv.org/abs/2404.13076 , https://arxiv.org/abs/2410.21819 , https://arxiv.org/abs/2406.07791 , https://arxiv.org/abs/2410.02736 , https://arxiv.org/abs/2310.13548

9. **Require reproducible findings from reviewers.**
   - What: each finding names a file, a failing command or test, and the observed output. Unreproduced findings are dropped or marked unverified.
   - When: every review round.
   - Caveat: CriticGPT catches more bugs but also hallucinates problems. Requiring a repro is **(inference)** from that result.
   - Sources: https://arxiv.org/abs/2407.00215 , https://arxiv.org/abs/2410.10934 (tool-using judge; 2024, one benchmark)

10. **Cap fix rounds and stop with a report.**
    - What: after a failing review or test, allow 2-3 fix rounds; stop on a repeated identical failure or a budget breach; then hand to a human with a status note.
    - When: always.
    - Caveat: the numeric cap is **(inference)**; no source gives an empirical cap. Supporting evidence: self-repair gains are modest once cost is counted and feedback quality is the bottleneck; "overthinking" in SWE-bench trajectories wastes compute (choosing the lowest-overthinking trajectory cut compute 43%).
    - Sources: https://arxiv.org/abs/2306.09896 , https://arxiv.org/abs/2502.08235 , https://arxiv.org/abs/2406.01297 , https://arxiv.org/abs/2507.02778

11. **Set explicit effort and budget rules, enforced in code.**
    - What: scale agent count to task difficulty in the orchestrator prompt. Anthropic's early versions spawned 50 subagents for simple queries. Multi-agent runs used about 15x the tokens of chat, and token usage explained 80% of BrowseComp variance.
    - When: any multi-agent run.
    - Caveat: prompt-level limits are advisory, and hard budgets must be enforced by code or wrapper scripts **(inference)**. AgentCore cost alarms detect spend; they do not block it.
    - Sources: https://www.anthropic.com/engineering/multi-agent-research-system , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-per-agent-cost.md

12. **Treat inter-agent messages and fetched content as untrusted; use least privilege.**
    - What: workers and reviewers get only the tools and permissions they need; read-only for research and review roles.
    - When: always, especially with web access or untrusted repo content.
    - Caveat: Prompt Infection shows injections can self-replicate across agents. The OWASP pages were read only at intro level.
    - Sources: https://arxiv.org/abs/2410.07283 , https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/ , https://genai.owasp.org/resource/agentic-ai-threats-and-mitigations/

## Anti-patterns

- Multi-agent for a small or tightly coupled task. Anthropic calls tightly coupled coding a poor fit; MAST reports multi-agent gains are often minimal.
- Parallel workers that edit the same files, or that each make their own design decisions.
- Letting the author judge its own work, or a same-model reviewer that sees the author's reasoning.
- Self-correction with no external signal. Studies find LLMs do not reliably self-correct reasoning without external feedback.
- Open-ended "keep going until it's good" loops with no round cap, termination condition or budget. AutoGen docs say always set a termination condition; CrewAI exposes `max_iter`.
- Editing or deleting failing tests to get green. METR documents this kind of reward hacking.
- Passing the whole transcript to every agent. Context degrades with length and distractors.
- Reviewer findings accepted without reproduction.
- Frameworks that hide prompts and responses (Anthropic's advice in Building effective agents).
- Shared mutable state with no ownership, such as several agents writing the same progress file **(inference)**.
- Putting message content or PII in traces or baggage by default; OTel marks content capture as opt-in and suggests references.

## Recommended loop for `ns run`

Default: **one agent** works the task on the `ns run` worktree, runs tests, commits, pushes `agent/<name>`, and prints the compare link. Use the loop below only when the task splits cleanly into independent parts (for example separate modules with their own tests), is large enough to exceed one context, or benefits from an independent review. Do not use it for small fixes, tightly coupled changes, refactors across shared files, or exploratory debugging.

The loop is a design **(inference)** assembled from the sources above. It has not been run in this repo. Whether kiro-cli in the headless runtime can spawn subagents with the isolation described is **unverified**; check the installed version before relying on it.

### Roles

| Role | Receives | Returns | Access |
|---|---|---|---|
| Orchestrator | User prompt, repo | `PLAN.md`, task split, final status | Read, write plan/progress files, spawn workers |
| Worker (one per task) | Brief (below), its file list | Commits on its own branch, short summary, path to its notes | Write only to owned files |
| Reviewer (one per worker) | Spec, acceptance criteria, diff, test output | `REVIEW-<task>.md` with findings | Read-only, can run tests |
| Integrator | Worker branches, plan, review files | Merged `agent/*` branch, final test run, summary | Merge and fix conflicts only |

Each role may be the same model with a different prompt. For reviewers, prefer a different model family if one is available, since this reduces self-preference bias (does not remove it).

### Steps

1. **Plan (orchestrator).** Read the task and repo. Write `PLAN.md`: goal and why, decisions already made (interfaces, naming, approach), tasks with owned files, acceptance criteria and the exact test command for each, and the budgets. Fix shared decisions here, before fan-out. If tasks cannot get disjoint file ownership, stop splitting and run single-agent.
2. **Brief (orchestrator).** Each worker brief contains: goal and why; constraints and decisions made; acceptance criteria and how to verify; input paths; output location and format; scope boundaries (files it may and may not touch); budget; and an instruction to return a short summary plus an artifact path. This template is a synthesis, not a sourced standard.
3. **Work (workers).** One worktree and one branch per worker (for example `agent/<task>-<n>`), created from the same base commit. Each worker implements one item at a time, runs the verification command, commits each item, and appends to its own progress file (one file per worker, so no shared writes). Tests are read-only: workers add tests for their own work but do not edit existing tests to pass. Install dependencies per worktree.
4. **Verdict (deterministic).** The integrator or a wrapper script runs tests, lint and build per branch. The result of those commands decides pass or fail. A model's claim of "done" does not count.
5. **Review (fresh context).** A reviewer starts without the worker's history. It gets the spec, the diff and the test output, not the worker's reasoning. It also gets a diff of test files and is told to flag any modified or removed tests. Every finding must include file, a repro command or failing test, and observed output. The orchestrator discards findings that do not reproduce.
6. **Fix rounds (cap 2-3).** Confirmed findings go back to the worker as a new brief with the repro. After each round, re-run step 4. Stop that task if: tests pass and no confirmed findings remain; the same failure repeats; the round cap is hit; or a budget is breached.
7. **Integrate.** The integrator merges worker branches onto one `agent/<name>` branch, resolves conflicts, and runs the full test suite. Merge versus rebase is a judgment call; no source compares them for agent branches **(inference)**. A merge order that follows the plan's dependencies keeps conflicts small. Cross-branch conflicts beyond trivial ones mean the split was wrong: report it rather than guess.
8. **Checkpoint (human).** Push only the agent branch to `origin`. Never push to `main`, `master` or `develop`. Print the compare link and a suggested PR title and description (as `kiro/steering/agent.md` requires). The human opens and merges the PR. Failures go in the summary: what failed, which round, which command, and what was left undone.

### File-based handoff

```
work/                      # inside the worktree, not committed unless wanted
  PLAN.md                  # goal, decisions, tasks, owned files, acceptance, budgets
  progress/<task>.md       # one writer per file: status, commits, open issues
  features.json            # [{id, description, owner, passes: false}]
  reviews/<task>.md        # reviewer output with repros
```

Keep `features.json` as structured data with a `passes` flag (from the long-running harness post). Only the integrator flips `passes` to true, and only after the deterministic check. Remove or gitignore the `work/` directory before the final commit unless the team wants it in the PR **(inference)**. The worktree disappears when the session ends, so anything worth keeping must be committed and pushed or saved under `/mnt/s3files`.

### Budgets and stop rules

- Per run: maximum workers (start at 2-3; Claude's agent-teams guidance suggests 3-5 teammates and starting read-only), maximum fix rounds (2-3), maximum tool calls per worker, a wall-clock limit, and a token ceiling. Specific values are **(inference)**; tune them from observed runs.
- Enforce in code or a wrapper script, not only in prompts. Prompts are advisory.
- Detect repeated identical tool calls or identical failing test output and stop **(inference)**.
- On any breach: stop, commit what is clean, push, and report. Do not start another round.
- Effort scaling rule for the orchestrator prompt: simple task, one agent; comparison or two to four independent parts, a few workers; more only with a written reason.

### When not to use the loop

- The task fits in one context and one file area.
- Changes are tightly coupled, or the design is still unclear.
- There is no test, build or other deterministic check to act as the verdict. Without one, reviewer and worker disagreements have no tiebreaker.
- Token budget is tight. Multi-agent runs cost far more than a single agent (about 15x chat in Anthropic's research system; roughly $20k for the 16-agent C compiler project).

## Enforcement: steering is advisory

`kiro/steering/agent.md` sets the rules (fork-based push, `agent/*` branches, no force push, no pushes to default branches, no pipeline edits, no cloud changes). Kiro's docs describe steering as guidance the model should follow, and note that custom agents do not auto-load it (https://kiro.dev/docs/steering/). A model can ignore it. Hard guarantees must come from permissions, credentials and checks outside the model.

Where enforcement could go. **All of this is unverified for the headless kiro-cli runtime in `ns run`**; confirm each against the installed version and the image before relying on it.

- **Kiro hooks** (PreToolUse, PostFileSave, Stop): could block `git push` to protected branches, `--force`, or edits to `.github/workflows/` and test files. Whether hooks run in headless mode is unverified. Source: https://kiro.dev/docs/hooks/
- **Custom agent permissions:** `tools` plus `permissions.rules` allow/deny lists could limit a reviewer to read tools, and `subagent/<name>` entries can restrict what an agent may spawn. The docs advise avoiding `"*"` in tools. Whether `ns run` can select a custom agent is unverified. Source: https://kiro.dev/docs/custom-agents/configuration-reference/
- **Credentials, not prompts, as the real boundary:** the push token is scoped to the developer's fork and cannot reach `<UPSTREAM_OWNER>/*`, which is the actual guard on upstream. The runtime role has no deploy rights by default. AgentCore documents that execution-role credentials are readable by code inside the VM, so keep that role least-privilege. Sources: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-security-best-practices.html , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html
- **AgentCore Policy** (Cedar) applies to tool calls through AgentCore Gateway only; direct SDK or shell calls bypass it. It offers a LOG_ONLY mode before ENFORCE. It likely does not cover git or shell commands inside the microVM **(inference)**. Sources: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal.html
- **Specs as approval phases:** Kiro specs (requirements, design, tasks) give human approval gates for interactive work; Quick Spec has none. A headless `ns run` has no such gate except the compare-link PR. Source: https://kiro.dev/docs/specs/
- **Runtime sessions** are one microVM per session and ephemeral, which limits blast radius but also means unpushed work is lost. Source: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html

## Observability and evaluation

- Trace one run end to end. OpenTelemetry GenAI agent spans define `invoke_agent`, `invoke_workflow`, `execute_tool` and `plan`; the convention is in Development status, and message content capture is opt-in (use references). Source: https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md
- AgentCore observability needs a one-time Transaction Search setup, uses ADOT, supports session id reuse and traceparent/baggage propagation; keep PII out of baggage. Source: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html
- Cost attribution per agent uses IAM principal tags, invocation logs, or spans with metric filters. Token counts appear only in spans. Alarms detect overspend after the fact. Source: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-per-agent-cost.md
- AgentCore evaluations (online, dataset and batch; batch and dataset in public preview) are framework-agnostic. They depend on cross-region inference, which matters for Canadian data residency, and `ca-central-1` availability is unverified. Sources: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/create-online-evaluations.html , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-evaluations.html , https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/batch-evaluations.html
- Trace-level monitoring helps catch gaming: OpenAI found a chain-of-thought monitor caught reward hacking better than an actions-only monitor, and a weaker model could monitor a stronger one. They advise not training against the monitor. Source: https://arxiv.org/abs/2503.11926

## Other pattern notes

- Fixed pipelines can beat open-ended agents: Agentless (localize, repair, validate) reported $0.70 per issue in mid-2024. Source: https://arxiv.org/abs/2407.01489
- Tool and interface design affects agent performance (SWE-agent ACI). Source: https://arxiv.org/abs/2405.15793
- Other loop papers: Reflexion https://arxiv.org/abs/2303.11366 , Self-Refine (about 20% absolute gain on subjective tasks) https://arxiv.org/abs/2303.17651 , SCoRe https://arxiv.org/abs/2409.12917 . Self-Correction Bench reports a 64.5% blind-spot rate in non-reasoning open models, cut 89.3% by appending "Wait".
- Framework notes: OpenAI Agents SDK distinguishes handoffs (control transfers) from agent-as-tool (caller keeps control) and offers `input_filter` https://openai.github.io/openai-agents-python/handoffs/ . AutoGen SelectorGroupChat shares full history and its cost grows with turns https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/selector-group-chat.html . CrewAI hierarchical mode has a manager that validates results, delegation off by default, and still runs roughly sequentially https://docs.crewai.com/en/learn/hierarchical-process . Claude Code subagents have their own context, tool allow/deny, `maxTurns` and worktree isolation https://code.claude.com/docs/en/sub-agents .
- Merge and PR tooling: GitHub merge queue requires workflows to trigger on `merge_group`; Copilot cloud agent opens one PR per task. `ns run` instead hands the human a compare link. Sources: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue , https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/create-a-pr

## Known gaps

- No source covers rebase versus merge for agent branches, or a dedicated integration agent. The integrator role is judgment.
- No sourced empirical cap for fix rounds.
- Google ADK and AG2 documentation could not be verified.
- Several papers were read at abstract level only.
- Headless kiro-cli behavior for hooks, custom agents and subagents is unverified.

## Sources

Orchestration and frameworks
- https://www.anthropic.com/engineering/multi-agent-research-system
- https://www.anthropic.com/engineering/building-effective-agents
- https://strandsagents.com/latest/documentation/docs/user-guide/concepts/multi-agent/multi-agent-patterns/
- https://openai.github.io/openai-agents-python/handoffs/
- https://docs.langchain.com/oss/python/langchain/multi-agent
- https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/selector-group-chat.html
- https://docs.crewai.com/en/learn/hierarchical-process

Context and handoff
- https://cognition.com/blog/dont-build-multi-agents
- https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
- https://code.claude.com/docs/en/sub-agents
- https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents

Reviewers and judges
- https://metr.org/blog/2025-06-05-recent-reward-hacking/
- https://arxiv.org/abs/2503.11926
- https://arxiv.org/abs/2310.01798
- https://arxiv.org/abs/2404.13076
- https://arxiv.org/abs/2410.21819
- https://arxiv.org/abs/2406.07791
- https://arxiv.org/abs/2410.02736
- https://arxiv.org/abs/2310.13548
- https://arxiv.org/abs/2407.00215
- https://arxiv.org/abs/2410.10934

Loops
- https://arxiv.org/abs/2303.11366
- https://arxiv.org/abs/2305.11738
- https://arxiv.org/abs/2406.01297
- https://arxiv.org/abs/2507.02778
- https://arxiv.org/abs/2306.09896
- https://arxiv.org/abs/2303.17651
- https://arxiv.org/abs/2407.01489
- https://arxiv.org/abs/2502.08235
- https://arxiv.org/abs/2409.12917
- https://arxiv.org/abs/2405.15793

Observability and evaluation
- https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-per-agent-cost.md
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/create-online-evaluations.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/dataset-evaluations.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/batch-evaluations.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations.html

Failure modes
- https://arxiv.org/abs/2503.13657
- https://www.trychroma.com/research/context-rot
- https://arxiv.org/abs/2410.07283
- https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/
- https://genai.owasp.org/resource/agentic-ai-threats-and-mitigations/

Git and parallelism
- https://code.claude.com/docs/en/worktrees.md
- https://docs.grok.com/build/agents-window/configuration/worktrees
- https://learn.chatgpt.com/docs/environments/git-worktrees
- https://code.claude.com/docs/en/agent-teams.md
- https://www.anthropic.com/engineering/building-c-compiler
- https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue
- https://docs.github.com/en/copilot/how-tos/use-copilot-agents/coding-agent/create-a-pr

Kiro and AgentCore controls
- https://kiro.dev/docs/hooks/
- https://kiro.dev/docs/custom-agents/configuration-reference/
- https://kiro.dev/docs/specs/
- https://kiro.dev/docs/steering/
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-sessions.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-security-best-practices.html
- https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html
