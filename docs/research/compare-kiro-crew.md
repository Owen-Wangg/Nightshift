# Kiro Crew: research and comparison with Kiro cloud sessions

Scope: read-only research. Sources are kiro.dev docs, changelog and blog pages fetched during this task. Third-party pages are labelled as such and are not treated as verified. Anything I could not confirm on kiro.dev is marked UNVERIFIED. Product pages change often; the pages cited below carry "Page updated" dates between Sept and Nov 2026.

## 1. What Kiro Crew is

- Crew is an open-source personal AI agent that runs locally or remotely on hardware you choose. It is persistent, self-learning and self-evolving. https://kiro.dev/docs/crew/
- It drives `kiro-cli` over the Agent Client Protocol. Conversations, memory and files stay on your disk. https://kiro.dev/changelog/crew/0-1/
- The kiro.dev product page describes it as an open-source AI workspace where agents keep working without you, remember corrections, and use only the access you grant (French page, my translation). https://kiro.dev/fr/crew/
- Source repository: https://github.com/kirodotdev/KiroCrew (found by search; not opened).
- It is a different thing from the "Kiro agents" marketing page, which describes agents running across local and cloud. https://kiro.dev/agents/

## 2. Features

- Surfaces: desktop app (macOS, Windows, Linux), web dashboard at `http://localhost:5476`, CLI (`kirocrew chat`), and bots for Slack, Discord, Telegram, Teams, Webex, WeCom, WeChat. https://kiro.dev/docs/crew/ , https://kiro.dev/changelog/crew/0-1/
- All channels share one memory and toolset. https://kiro.dev/changelog/crew/0-1/
- Task Runner: `kirocrew run TASK.md` decomposes a spec, executes, tests, retries, and checkpoints to disk. Described as designed for 10+ hour runs. https://kiro.dev/changelog/crew/0-1/
- Scheduling: cron jobs, heartbeats and webhook triggers. https://kiro.dev/docs/crew/ , https://kiro.dev/changelog/crew/0-1/
- Memory: semantic search with local embeddings; corrections saved as lessons; a Knowledge Library. Auto-ingest became opt-in in 0.3. https://kiro.dev/changelog/crew/0-1/ , https://kiro.dev/changelog/crew/0-3/
- Extensions: in-dashboard App Store, TypeScript and Python SDKs, Skills (markdown), and MCP servers. https://kiro.dev/changelog/crew/0-1/
- Computer Use (native app control): off by default, macOS only in 0.1. https://kiro.dev/changelog/crew/0-1/
- Artifacts with version history and one-click deploy to your own AWS account. https://kiro.dev/docs/crew/features/
- Built-in agent browser and "Crew Mode" (parallel sub-sessions per topic) in 0.3. https://kiro.dev/changelog/crew/0-3/

## 3. How agents are orchestrated

| Mechanism | What it does | Source |
|---|---|---|
| Subagents | Isolated background agents spawned by the agent or via `kirocrew spawn run [--async]`. Results are injected into the parent conversation. | https://kiro.dev/docs/crew/features/subagents/ |
| Workflows | Authored Python scripts that run agents in stages: fan-out, pipeline, judge-and-verify. The agent usually writes the script. | https://kiro.dev/docs/crew/features/workflows/ |
| Conductor | Decomposes a large goal into work items, starts a session per item, checks acceptance criteria, and decides the next round. Runs on a monitor loop. | https://kiro.dev/docs/crew/features/workflows/ |
| `session_send` | Delivers a message into another session as its next turn, so a coordinator can direct peer sessions. | https://kiro.dev/docs/crew/features/workflows/ |
| Task Runner | Single-spec autonomous run with checkpoints. | https://kiro.dev/docs/crew/ |
| Crew Mode | Dispatches topics from one chat to parallel sub-sessions. | https://kiro.dev/changelog/crew/0-3/ |

Subagent details (https://kiro.dev/docs/crew/features/subagents/):

- Each subagent gets its own session with memory injection but does not see the parent's in-progress work.
- Concurrency cap is auto-sized from host memory and CPU. A spawn is refused under memory pressure.
- Each subagent may run up to three hours and 1000 tool calls.
- A single-task delegation is refused unless a reason is given (for example `fresh_context`, `bulk_data`).
- Accepted work goes into a durable queue that survives a Gateway restart.
- Subagents inherit the parent's approval mode. With Autopilot on, their calls are auto-approved and deny rules still apply.
- Results are kept about an hour after delivery.

Other limits from https://kiro.dev/docs/crew/features/workflows/: a chat turn can run up to four hours. The monitor-loop ceiling `monitoring.max_runtime_secs` defaults to seven days and can be raised to thirty.

Agent backends: the harness is selectable per new session: Kiro CLI (default, fullest integration), Claude Code, Kiro Agent (KAS), Codex, OpenCode, Pi, goose, MiMo Code, DeepSeek Harness. All but Kiro CLI are marked Experimental. https://kiro.dev/docs/crew/features/agent-backends/

## 4. Where it runs

- On your own machine, in a local container, or on a remote machine you control. https://kiro.dev/docs/crew/
- The desktop app starts a bundled Gateway, or connects to a remote Gateway over an SSH tunnel. https://kiro.dev/docs/crew/
- Multi-instance (preview, off by default): one hub dashboard manages remote crews on SSH hosts, EC2 via SSM, or disposable Fargate tasks. https://kiro.dev/docs/crew/features/multi-instance/
  - Fargate crew tasks live six hours by default, with at most ten at once.
  - Both machines must run the same Crew version.
- 0.3 added "launch a cloud crew from the dashboard as a restartable job". https://kiro.dev/changelog/crew/0-3/ The details of this feature are UNVERIFIED (no page read).
- Node.js 22 is the minimum from 0.3. https://kiro.dev/changelog/crew/0-3/

## 5. Pricing

- Crew itself: the software is open source and "no server to rent, no account to create" (https://kiro.dev/changelog/crew/0-1/). I found no Crew price page. Whether Crew has a separate price: UNVERIFIED.
- Model usage: the default backend is Kiro CLI, and the Kiro Agent backend "signs in with your Kiro account" (https://kiro.dev/docs/crew/features/agent-backends/). The Kiro pricing page I could fetch returned only a fragment ("Credit pooling for teams of 2 or more"). https://kiro.dev/pricing/
- Search snippet from the pricing page: credit pooling seats at $20/seat/month, 500 included credits per seat, add-on credits $0.04 each. https://kiro.dev/pricing/ (snippet only; page body not retrievable).
- A third-party article says every bot result shows the model and credits used, and that paid plans start at $20/month for 1,000 credits. https://www.datastudios.org/post/aws-kiro-crew-bots-generally-available-memory-schedules (third-party, UNVERIFIED against kiro.dev).
- How Crew usage on non-Kiro backends (Claude Code, Codex, etc.) is billed: UNVERIFIED. Presumably by those vendors, but no source states it.
- Cloud sessions pricing: UNVERIFIED. The blog says "preview" and gives no price. https://kiro.dev/blog/cloud-sessions/

## 6. Security

Source for this whole section: https://kiro.dev/docs/crew/security/ unless stated.

- Defense in depth, checked per tool call: owner lock, denied commands, governance ceiling (Policy ∩ Profile, tightest wins), sensitive-path blocks, tool approval, input validation, OS sandbox, output redaction.
- OS sandbox: Linux user/mount namespaces, macOS Seatbelt. Modes `auto` (default), `strict`, `off`. It fails closed on unsupported platforms.
- Approval levels: Automatic (default), Interactive, Trust command, Trust tool, Autopilot. Denied commands and sensitive-path blocks apply even in Autopilot.
- Default behavior note: the default approval level is "Automatic", where calls that pass the deny, governance and sandbox gates run without a prompt. This is a more permissive default than interactive approval.
- Gaps the docs state themselves: a tool pre-approved in Claude Code's own settings bypasses Crew's approval flow, deny rules and audit log. MCP tools in an owner-written `autoApprove` list also skip the tool gate by default (`mcp.honour_auto_approve` is on).
- Secrets: encrypted local vault, credential redaction on outputs, environment scrubbing for subprocesses.
- Channels: each is locked to authorized users (allowlists, or owner ID for Slack). Dashboard requires a token. Unauthorized messages are dropped and logged.
- Audit: every decision is logged. `kirocrew security verify` checks log integrity.
- Fleet policy: an admin can publish one `security_policy.json` at a URL for all hosts.
- Opt-in sandbox and the 137 built-in denied-command patterns were announced in 0.1 (https://kiro.dev/changelog/crew/0-1/). The security page now lists `auto` as the sandbox default. I did not reconcile the two statements. UNVERIFIED which applies in the current release.
- `kirocrew logout` revokes refresh tokens from 0.3. https://kiro.dev/changelog/crew/0-3/
- I did not find a SOC 2 or similar compliance statement for Crew. UNVERIFIED.

## 7. Data residency

- Crew stores conversations, memory and files on the host you run it on, and embeddings run locally. https://kiro.dev/changelog/crew/0-1/
- Prompts still go to whichever model backend you choose. For the Kiro backend, regions follow Kiro model policy. Examples: one model "uses cross-region inference within the US geography" (https://kiro.dev/changelog/models/page/2/); an enterprise-governance page says another model's inference runs only in the US geography (https://kiro.dev/docs/enterprise/governance/model/). Which region a given Crew session uses: UNVERIFIED.
- Data flow for third-party backends (Claude Code, Codex, goose and others): UNVERIFIED. It depends on the vendor.
- What telemetry Crew sends, if any: UNVERIFIED.

## 8. Crew compared with Kiro cloud sessions

| Aspect | Kiro Crew | Kiro cloud sessions |
|---|---|---|
| What it is | Open-source personal agent platform you run | Kiro agent harness in a managed cloud sandbox |
| Where it runs | Your machine, container, or remote host you control | Managed cloud sandbox, tied to your Kiro account |
| Setup | Install app or wheel, sign in to Kiro | Admin enables Cloud Sessions in Kiro Settings in the AWS account that owns the profile (IAM Identity Center orgs) |
| State | On your disk | In the sandbox; delete removes session and sandbox |
| Clients | Dashboard, desktop, CLI, chat bots | Kiro Web, IDE Agent Focus, CLI `--cloud`, mobile |
| Orchestration | Subagents, workflows, conductor, Task Runner | Autopilot or Autonomous mode; automations that open PRs |
| Model/harness | Several backends; Kiro CLI default | Kiro agent harness |
| Region | Your host; model inference varies | `us-east-1` only per the preview blog; docs mention Frankfurt profiles for CLI |
| Status | Open source, versioned releases (0.1 to 0.13 referenced) | Preview |

Sources: https://kiro.dev/docs/cloud-sessions/ , https://kiro.dev/blog/cloud-sessions/ , https://kiro.dev/docs/crew/ , https://kiro.dev/blog/introducing-automations/ (search snippet only for automations).

Cloud session specifics from https://kiro.dev/docs/cloud-sessions/ and the blog:

- Sessions clone repos you pick at creation. GitHub and GitLab are supported, and providers can be mixed.
- Local profile skills and steering do not carry over; the session uses the cloud profile managed in Kiro Web. Workspace `.kiro/` content comes with the repo.
- Local-file features (checkpoints, revert, file pickers, hooks links) are unavailable. Supervised mode is not available yet.
- Admins can attach the sandbox to a VPC connection (IDE 1.4.236 or later).

Region note: the blog says Cloud Sessions are in `us-east-1` only. A docs page for the CLI mentions Kiro profiles in Europe (Frankfurt) and a general changelog snippet says "Available in US East (N. Virginia) and Europe (Frankfurt)". These conflict or are from different dates. Current regions: UNVERIFIED.

Main difference: Crew keeps state and execution on infrastructure you operate, and you carry the security and uptime burden. Cloud sessions are run by Kiro, are governed by an AWS admin toggle, and put the workspace in a managed sandbox.

Crew can also use cloud compute you own (EC2, Fargate), so "remote" does not mean "managed by Kiro".

## 9. Open questions

- Official price of Crew beyond Kiro credits, and billing on non-Kiro backends.
- Cloud sessions price and limits after preview.
- Current regions for each product and where Crew inference runs.
- Compliance certifications.
- Details of "cloud crew" launch from the dashboard.

## 10. Method

- Fetched: kiro.dev pages for Crew docs, subagents, workflows, multi-instance, agent backends, security, changelog 0.1 and 0.3, cloud-sessions docs and blog. Used web search to discover URLs.
- Fetch of https://kiro.dev/docs/crew/configuration/ and https://kiro.dev/pricing/ returned little or nothing useful. Their search snippets are cited as snippets.
- No code was changed. The only change is this file.
