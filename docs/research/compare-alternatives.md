# Comparable alternatives to a self-hosted AgentCore runner

Researched 2026-12-08 from vendor documentation only. Every product claim has a source URL. Anything I could not confirm is marked **UNVERIFIED**. Vendor pages change often and some of these are beta, so recheck before deciding. Nothing in this repository's code was changed or run.

The baseline is `kr` (README.md, [docs/user-guide.md](../user-guide.md), [docs/deployment-guide.md](../deployment-guide.md)): each developer gets a runtime in the team's own AWS account, and `ns run` pushes work to an `agent/*` branch.

## 1. GitHub Copilot coding agent ("Copilot in the cloud" / cloud agent)

Source for this section unless noted: https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent

- **Where it runs.** Three environment choices: a GitHub cloud sandbox, a GitHub Actions runner, or a remote custom environment. Actions-based sessions support custom compute, network setup and self-hosted runners. Cloud sandboxes do not.
- **Data control.** Works only on GitHub-hosted repositories. Cloud sandboxes honor repository and organization firewall allowlists and content exclusions. Chat data is kept 28 days for Actions sessions and for the life of the account for cloud sandboxes. Training use of data is UNVERIFIED (not on the page I read).
- **Pricing.** Needs a paid Copilot plan. Cloud sandboxes are metered at $0.000024 per vCPU-second, $0.000003 per GiB-second of memory and $0.005 per GiB-month of snapshot storage, drawn first from a monthly included allowance: https://docs.github.com/en/billing/concepts/product-billing/cloud-and-local-sandboxes . Model usage is billed separately as AI credits on the same page's "Bundled AI credits" note. The rate per credit is UNVERIFIED.
- **Parallelism.** One branch and one pull request per task. Number of simultaneous tasks: UNVERIFIED.
- **Limits.** Actions-based sessions stop after 59 minutes.
- **BYO account.** No own-cloud option for the sandbox. Self-hosted runners (Actions mode) and a "Remote" custom environment are the nearest equivalents. Model choice is limited to GitHub's list, so BYO model key is UNVERIFIED.

## 2. OpenAI Codex cloud

Sources: https://learn.chatgpt.com/docs/cloud and https://learn.chatgpt.com/docs/pricing (the developers.openai.com URLs redirect here).

- **Where it runs.** In "the cloud", in an environment you configure, started from web, mobile, desktop app or CLI. Repositories come from a connected GitHub or GitLab account. The hosting provider and region are UNVERIFIED.
- **Data control.** Network access can be limited to chosen destinations, and credentials are supplied as network secrets for allowed HTTPS services. Retention and training terms: UNVERIFIED (page not found).
- **Pricing.** Shared with ChatGPT plans. Plus, Pro, Business, Enterprise and Edu include a usage allowance, extendable with credits. API-key sessions are billed at API prices, but the pricing page says API-key use has "no cloud-based features". Cloud tasks "may use more of your allowance than local messages". Dollar prices per plan: UNVERIFIED (not on the fetched part).
- **Parallelism.** "Each task has its own workspace" and tasks keep running while your computer sleeps. A concurrent-task limit is UNVERIFIED.
- **BYO account.** UNVERIFIED. No self-hosted option appears on the pages I read.

## 3. Claude Code on the web, self-hosted environments and GitHub Actions

### 3a. Claude Code cloud sessions

Sources: https://code.claude.com/docs/en/claude-code-on-the-web , https://code.claude.com/docs/en/self-hosted-environments , https://code.claude.com/docs/en/data-usage

- **Where it runs.** By default in an Anthropic-managed VM. Team and Enterprise organizations can route sessions to a self-hosted environment, a runner on their own hosts (public beta, off by default). Anthropic's control plane still queues the session, and the session's event stream and, by default, model inference go out over HTTPS to `api.anthropic.com`.
- **Data control.** Anthropic-hosted: the repository is cloned into the VM, Anthropic stores the transcript, and GitHub credentials stay on Anthropic's servers behind a proxy. Commercial plans (Team, Enterprise, API) are not used for training by default and have 30-day retention. Consumer plans can be trained on if the setting is on. Zero data retention is available to qualified Enterprise accounts only.
- **Pricing.** Counts against the plan's usage limits. "No separate charge for the cloud VM". Available on Pro, Max, Ultra, Team and some Enterprise seats.
- **Parallelism.** Each `claude --cloud` command starts its own session and they run at the same time, but they "share rate limits" with all other Claude usage. A hard session cap: UNVERIFIED.
- **BYO account.** Partly. Self-hosted runners put execution in your network. `--cloud` does not work when Claude Code is configured for Amazon Bedrock or another third-party provider.
- **Limits.** Repository cloning and pull requests in Anthropic-hosted environments require GitHub (GitHub Enterprise Server is supported on Team and Enterprise).

### 3b. Claude Code GitHub Actions

Source: https://code.claude.com/docs/en/github-actions

- **Where it runs.** Inside your repository's GitHub Actions workflows, triggered by `@claude` mentions or any GitHub event. Whether the job uses GitHub-hosted or self-hosted runners is your workflow's choice. The page text I read does not say so, so treat that as UNVERIFIED.
- **Pricing.** You supply either an `ANTHROPIC_API_KEY` or a `CLAUDE_CODE_OAUTH_TOKEN` (subscription) as a repository secret. Actions minutes billing is GitHub's and is not described on this page.
- **Parallelism, data control.** UNVERIFIED on the page read. Parallelism follows normal Actions concurrency (inference, not confirmed).
- **BYO account.** Yes for the compute side, since it is your repository's workflow. Bedrock as a model provider here: UNVERIFIED.

## 4. Devin (Cognition)

Sources: https://docs.devin.ai/get-started/devin-intro and https://devin.ai/pricing

- **Where it runs.** Cloud workspace with shell, IDE and browser (Devin Cloud). The hosting provider is UNVERIFIED. The Enterprise plan lists a "dedicated deployment option" and a row "Deploy in your virtual private cloud (VPC)"; the table cells did not survive extraction, so which plans include VPC is UNVERIFIED beyond Enterprise.
- **Data control.** SSO on Teams, SCIM, role-based access and "teamspace isolation" on the Enterprise card. Retention and training terms: UNVERIFIED.
- **Pricing.** Free $0, Pro $20/month, Max $200/month, Teams $80/month flat plus shared on-demand credits for up to 100 members, Enterprise custom. Pro lets you buy extra usage at API pricing. The per-credit price: UNVERIFIED.
- **Parallelism.** Concurrent sessions limit "up to 150" (per user on Teams). "Free mode" concurrency is 2 on Pro and Teams (per user), 4 on Max.
- **BYO account.** Only through an Enterprise VPC deployment (details UNVERIFIED). Git hosts: GitHub, GitLab, Bitbucket, plus custom providers on higher plans.

## 5. Amazon Bedrock AgentCore, self-hosted (generic)

Sources: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-how-it-works.html and https://aws.amazon.com/bedrock/agentcore/pricing/

- **Where it runs.** AgentCore Runtime in your AWS account. Compute types: microVMs (serverless) or Instances (EC2 in your account, sessions up to 14 days). Each microVM session has isolated CPU, memory and filesystem.
- **Data control.** You own the account, IAM, network mode, image and logs. Inbound auth is IAM SigV4 or OAuth 2.0. Session memory is sanitized when the microVM ends. Model-provider data handling is whichever model you call.
- **Pricing.** microVMs: per-second CPU and memory consumption (I/O wait is not billed for CPU). Pricing-page example rates are $0.1276 per vCPU-hour and $0.0169 per GB-hour. Instances: EC2 on-demand plus a management fee (12% in the page's example). Plus ECR, data transfer and model costs.
- **Parallelism.** Each `runtimeSessionId` gets its own microVM. Sessions last up to 8 hours and end after 15 minutes idle by default. Account concurrency quotas: UNVERIFIED (quota page returned no data).
- **BYO account.** Yes, by definition. Platform V2 sessions can reach 8 vCPU and 32 GB with a committed baseline.
- **Not included.** It is a runtime, not a coding agent. Agent, git workflow, job tracking and guardrails are yours to build.

## 6. Comparison against `kr` (self-hosted AgentCore runner)

`kr` facts come from this repository: README.md, docs/user-guide.md (limits table, `ns fan`), docs/deployment-guide.md (session lifecycle, cost).

| | Copilot cloud agent | Codex cloud | Claude Code cloud / Actions | Devin | AgentCore, generic | `kr` runner |
|---|---|---|---|---|---|---|
| Runs where | GitHub cloud sandbox, Actions runner or remote env | OpenAI cloud env (host UNVERIFIED) | Anthropic VM; your runner (self-hosted env, Team/Enterprise beta); Actions workflow | Cognition cloud; Enterprise VPC option (details UNVERIFIED) | Your AWS account | Your AWS account, one microVM runtime per developer |
| Data control | Org firewall allowlist, content exclusions; chat kept 28 days or account life | Network allowlist, secrets; retention UNVERIFIED | Commercial: no training, 30-day retention; self-hosted env keeps code in your network | SSO, SCIM, isolation (Enterprise); retention UNVERIFIED | Full: your IAM, VPC, KMS options, logs | Job logs and files in your S3 bucket; prompts go to Kiro (terms outside this repo, UNVERIFIED) |
| Pricing model | Seat plan + vCPU/GiB-second sandbox meters + AI credits | ChatGPT plan allowance + credits | Plan usage limits, no VM charge; Actions: API key or token | $20 / $80 / $200 per month plans, credits, Enterprise custom | Per-second consumption, or EC2 + fee | AWS runtime usage + NAT + S3, plus Kiro credits billed outside AWS |
| Parallelism | One branch and PR per task; task cap UNVERIFIED | Separate workspace per task; cap UNVERIFIED | Many sessions, shared rate limits | Up to 150 sessions; 2-4 in Free mode | One microVM per session; quota UNVERIFIED | `ns fan --new-session` gives each group of up to 3 jobs its own microVM |
| BYO account | No (Actions self-hosted runners only) | UNVERIFIED | Self-hosted env or Actions; `--cloud` not with Bedrock | Enterprise VPC only | Yes | Yes (required) |
| Repo hosts | GitHub only | GitHub, GitLab | GitHub (GHES on Team/Enterprise) | GitHub, GitLab, Bitbucket, custom | Any | GitHub (token-based) |
| Time limits | 59 min on Actions | UNVERIFIED | UNVERIFIED | UNVERIFIED | 8 h session, 15 min idle default | 7 h 30 min job, 8 h session, 1 h idle default |
| Setup effort | Low | Low | Low (web), medium (self-hosted env) | Low | High, build it all | Medium: admin deploys base stack and image once, then each developer runs `ns onboard` |

Takeaways, limited to what the sources show:

- Only AgentCore and `kr` guarantee that compute, storage and network sit in your own AWS account. Claude self-hosted environments and Devin Enterprise VPC offer partial equivalents.
- `kr` adds a coding-agent workflow (branch push, guard hook, job tracking) on top of the bare runtime, but it depends on Kiro for the model and keeps parallelism limited to one microVM per session.
- The hosted products offer less setup and higher parallel limits (Devin up to 150). Their cost is less control over where code and transcripts live.

## 7. Gaps

Codex retention and BYO options, Devin retention and VPC scope, Copilot AI-credit rates and concurrency, Claude Actions runner choice, and AgentCore concurrency quotas are UNVERIFIED because the pages I could fetch did not state them.
