# Kiro cloud sessions / Kiro Web: research

Research only; no code changed. Sources were fetched from kiro.dev during this session.
Docs pages carry "Page updated" dates in Nov 2026. Cloud sessions and Kiro Web are labelled
"Preview" in several sources. Anything not confirmed on a page I read is marked UNVERIFIED.

## 1. What it is and how it runs

- A cloud session runs the Kiro agent in an isolated cloud sandbox instead of on your machine.
  Clients: Web, IDE, CLI, Mobile. Source: https://kiro.dev/docs/guides/running-kiro-in-the-cloud/
- Kiro Web (app.kiro.dev) is the browser front end. Modes: default (interactive), Spec, and
  Autonomous (plan, implement, open PR/MR). Kiro never merges automatically.
  Source: https://kiro.dev/docs/web/
- Kiro Web always ran in a cloud sandbox. Cloud sessions extend that to the CLI and IDE.
  Source: https://kiro.dev/blog/agentic-engineering-in-the-cloud/ (search snippet only)
- The same harness and `.kiro/` config are used on every surface.
  Source: https://kiro.dev/docs/
- IDE: Agent Focus Mode has a Cloud Sessions section; sessions can be pinned, opened in Kiro Web,
  attached from the CLI, or deleted. Autonomy levels offered: Autopilot and Autonomous.
  Supervised mode, rename, checkpoints/revert and local file pickers are not available in cloud
  sessions. Source: https://kiro.dev/docs/cloud-sessions/
- CLI: start with `kiro-cli --cloud`; `/repo` selects repos. Source: https://kiro.dev/blog/cloud-sessions/
- Each sandbox includes headless Chrome with Playwright MCP, agent-browser and Chrome DevTools MCP.
  Source: https://kiro.dev/docs/web/sandbox/
- Work continues when the client disconnects. Source: https://kiro.dev/blog/cloud-sessions/

## 2. Where code and data live

- The repo is cloned from GitHub/GitLab into the sandbox. Your local working copy and local
  `~/.kiro` are not sent. Source: https://kiro.dev/docs/guides/running-kiro-in-the-cloud/
- Session files stay in the sandbox with the session so you can reattach from any surface.
  Deleting the session removes its sandbox. Source: https://kiro.dev/docs/web/sandbox/
- Project `.kiro/` config comes with the repo. Personal config (steering, agents, skills, hooks,
  Powers, MCP) must be uploaded via Configuration Sync or created in Kiro Web; sync is
  local-to-cloud only. Source: https://kiro.dev/docs/guides/running-kiro-in-the-cloud/
- Secrets: sandbox env vars and secrets are "encrypted at rest and injected only into the sandbox
  at runtime". Source: same guide.
- Sandbox lifetime wording differs: the Kiro Web launch post says a sandbox is "destroyed when
  [the session] ends" (https://kiro.dev/blog/introducing-kiro-web/); the docs say state is kept
  with the session until deleted (sandbox page above). Exact retention period: UNVERIFIED.

## 3. Pricing and credit model

- Cloud sessions: "included with your existing Kiro plan, with no separate charge for cloud
  compute." Source: https://kiro.dev/docs/cloud-sessions/ (text seen in a search snippet; my
  direct fetch of that page returned a shorter version without this sentence).
- Kiro Web requires a paid plan: Pro, Pro+, Pro Max or Power. Free tier not supported.
  Sources: https://kiro.dev/docs/web/ , https://kiro.dev/docs/web/setup/
- Plan credits per month: Free 50, Pro 1,000, Pro+ 2,000, Pro Max 5,000, Power 10,000. Add-on
  credits can be bought on paid tiers. Credits are consumed fractionally per request.
  Source: https://kiro.dev/docs/billing/
- Pro is $20/month (billing doc example); Pro+ is $40 (same page). Other prices: see
  https://kiro.dev/pricing/ (page text I could read lacked a price table; UNVERIFIED).
- From 1 Nov 2026: first upgrade gets the rest of the month free on Pro plus 500 trial credits
  (expire after 12 months); plans are prorated to the second. Source: https://kiro.dev/docs/billing/
- Kiro Web credits were 50% off until 29 May 2026 (launch promo, expired).
  Source: https://kiro.dev/blog/introducing-kiro-web/
- Credits per cloud-session task or hour: UNVERIFIED (not found).
- Teams: credit pooling for 2+ seats exists. Source: https://kiro.dev/pricing/ and
  https://kiro.dev/docs/enterprise/getting-started/ (snippet).

## 4. Limits

- Up to 10 concurrent cloud sessions. Source: https://kiro.dev/docs/cloud-sessions/ (search snippet).
- Repos are fixed at session creation; use a new session for a different set.
  Source: https://kiro.dev/docs/cloud-sessions/
- VPC connections: 100 per profile, 1-20 subnets, 1-5 security groups per connection, one VPC
  per sandbox, one IP per running sandbox. Source: https://kiro.dev/docs/cloud-sessions/vpc/
- CLI needs 2.17+ (or 3.4.0+ for Frankfurt profiles) to attach from a terminal; IDE needs
  1.4.236+ to show VPC details. Source: https://kiro.dev/docs/cloud-sessions/
- Max session duration, CPU/RAM/disk size, per-task time limit: UNVERIFIED (not found).
- Separate Kiro reviewer preview limits (50 files, 8,000 lines, 10 reviews/day) apply to the
  VS Code reviewer, not to cloud sessions. Source: https://kiro.dev/changelog/

## 5. Security and network

- Network access levels: repository access only, common dependencies (plus custom allow-list),
  or open internet. Open internet raises prompt-injection and secret-extraction risk.
  Source: https://kiro.dev/docs/guides/running-kiro-in-the-cloud/
- The agent never pushes to your main branch; it opens a PR/MR. It respects branch protection.
  Sources: same guide; https://kiro.dev/docs/web/github/
- Enterprise VPC connections give each sandbox a network interface in your subnets (tagged
  ManagedByKiro). Enterprise plan, IAM Identity Center profiles, us-east-1 only, preview.
  The connection is profile-wide, not per group; developers cannot change network access while
  it is in use. Sources: https://kiro.dev/docs/cloud-sessions/vpc/ ,
  https://kiro.dev/changelog/cli/3-5/ (snippet)
- Admin gate: Identity Center orgs must enable Cloud Sessions in Settings > Kiro Settings.
  Okta and Entra ID orgs can also use Kiro Web after an admin enables it. Kiro Web needs a Kiro
  profile, not a Q Developer profile. Sources: https://kiro.dev/docs/web/ ,
  https://kiro.dev/docs/web/setup/
- Repos you select are trusted input: the agent follows instructions in repo code, even
  malicious ones. Source: https://kiro.dev/docs/web/setup/
- SOC/ISO/compliance certifications for cloud sessions: UNVERIFIED.

## 6. Data residency and data use

- Kiro Web availability: profiles in us-east-1 and eu-central-1 (Frankfurt).
  Source: https://kiro.dev/docs/web/
- The cloud sessions blog (undated) says us-east-1 only, so it conflicts with the docs above.
  Source: https://kiro.dev/blog/cloud-sessions/. Treat the docs page (dated Nov 2026) as newer;
  UNVERIFIED which is current.
- Stored content: free and individual subscribers' prompts/responses are stored in us-east-1.
  Enterprise content is stored in the region of the profile. Source:
  https://kiro.dev/docs/privacy-and-security/data-protection/
- Inference may run in other regions (cross-region inference, some models Global); this does
  not change where content is stored. Same source.
- Service improvement: free and individual subscribers' content may be used unless they opt
  out; enterprise content is not used. Same source. Whether the opt-out covers cloud-session
  content specifically: UNVERIFIED (the page describes the IDE setting).
- Encryption: TLS 1.2+ in transit; AWS-owned KMS keys at rest; enterprise admins can use
  customer-managed keys. Same source. Whether sandbox disks use those keys: UNVERIFIED.
- Abuse-detection retention: up to 30 days for flagged/all traffic for some models; Free tier
  inputs up to 60 days. Same source.

## 7. Parallelism

- Each cloud session is its own isolated environment, so several can run at once without
  competing for local CPU/memory. Source: https://kiro.dev/docs/guides/running-kiro-in-the-cloud/
- Cap: 10 concurrent sessions (see section 4).
- Autonomous mode coordinates specialized sub-agents inside a session.
  Source: https://kiro.dev/blog/introducing-kiro-web/
- If several users assign the same GitHub issue, Kiro creates a separate task and sandbox for
  each. Source: https://kiro.dev/docs/web/github/

## 8. GitHub (and GitLab) integration

- Install the "Kiro Agent" GitHub app once per org/account; each user then connects their
  account. A repo is usable only if the app has access and the user has write permission.
  Source: https://kiro.dev/docs/web/github/
- Start work from an issue by adding the `kiro` label or commenting `/kiro`. On PRs, `/kiro all`
  addresses all comments and `/kiro fix` addresses one thread. Same source.
- The agent creates a feature branch from the default branch, commits with user and agent as
  co-authors, and opens PRs. PRs come from the app by default; a setting makes them come from
  your GitHub user. Same source.
- Multi-repo work in one session, with coordinated PRs. Source:
  https://kiro.dev/blog/introducing-kiro-web/
- App permissions are broad: read/write on Actions, Checks, Contents, Issues, Pull requests and
  Workflows, plus read on Administration. Owners can revoke by removing repo access. Same GitHub
  doc.
- GitLab: supported via personal access token (`api` scope gives full access). Source:
  https://kiro.dev/docs/web/setup/

## 9. Gaps and conflicts to resolve before relying on this

- Credit cost per cloud task, session duration/resource limits, retention of stopped sandboxes.
- The 10-concurrent-session cap and "no separate compute charge" come from a search snippet;
  re-check on the live page.
- Region availability conflict (section 6).
- I did not run a cloud session; nothing here is hands-on tested.
