# Getting started

This page is for someone who is new to Nightshift, or who sets it up alone with no team lead. It points to the other guides for detail.

## What you need

- An **AWS account** you may create resources in. A solo developer is their own lead. Ask your AWS administrator, or create a personal account at [aws.amazon.com](https://aws.amazon.com).
- The **AWS CLI v2** ([install guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)), configured with a profile that can sign in (`aws sso login --profile NAME` or access keys).
- **uv** ([install guide](https://docs.astral.sh/uv/getting-started/installation/)) and **git**. `ns ship` also needs the GitHub CLI `gh`.
- A **GitHub fine-grained token** on your own account, limited to the repositories the agent may push to, with Contents and Pull requests set to read and write. `ns onboard` prints the page address and the settings.
- An engine. **Claude** (the default) needs Anthropic model access enabled in Amazon Bedrock: in the AWS console open Amazon Bedrock, then Model access. **Kiro** (optional) needs a Kiro Pro+ subscription and an API key from [app.kiro.dev](https://app.kiro.dev).
- A Region from this list: `us-east-1`, `us-east-2`, `us-west-2`, `eu-west-1`, `eu-central-1`, `ca-central-1`.

Install `ns` (a fork installs the same way: replace `Owen-Wangg` with the fork owner):

```bash
uv tool install "git+https://github.com/Owen-Wangg/Kiro-AgentCore#subdirectory=kr"
ns doctor
```

`ns doctor` works before you onboard. It checks `git`, `aws`, your AWS login and Region and whether the shared base stack exists, and ends with the next step.

## "I am alone": lead and developer in one person

There are two roles. The **lead** sets up the AWS account once. A **developer** onboards to it. When you work alone you do both, in this order.

**Lead steps (once per AWS account):**

```bash
aws sso login --profile NAME
ns admin deploy-base --profile NAME --region us-east-1   # shared network, storage and registry
ns admin build-image --profile NAME --region us-east-1   # builds the agent image in the cloud
```

Use the [Deployment Guide](deployment-guide.md) for the options and the cost. A Claude job costs what Bedrock charges for its tokens; there is no hard monthly cap, because budgets only send email.

**Developer steps:**

```bash
ns onboard --profile NAME --region us-east-1
```

`ns onboard` prints a plan (account, Region, name, engines) and asks you to confirm; `--yes` skips the question. It asks for your engines, your GitHub token, a monthly budget and an alert email (the email defaults to `git config user.email`). It takes 3 to 5 minutes and is safe to run again. Confirm the AWS email to the alert address, or no alert arrives. It ends with a short list of next steps.

## Your first job

From inside any git repository whose code is pushed to GitHub:

```bash
ns exec "echo hi"
ns run "Explain what this repository does"
ns status
ns logs
ns stop
```

Expected output:

- `ns exec` prints `hi`. It runs on your local files with no AI.
- `ns run` prints a job id (the last four characters work as a short name) and returns. The agent works in the cloud; you can close the laptop.
- `ns status` lists the job. A finished job shows its run time and a cost such as `~$0.42` (`-` when unknown, for a running job, or for Kiro), and a failed job shows why. Under the table, `Today: $X across N jobs; M not priced` adds up the day.
- `ns logs` prints the agent's output. A task that changes code ends with an `agent/*` branch on your fork and a link to open the pull request.
- `ns stop` ends the session so it stops billing.

## Glossary

| Term | Meaning |
| :--- | :------ |
| microVM | The small private cloud machine (Amazon Bedrock AgentCore) that runs your jobs. Nobody else uses yours. |
| session | One running microVM. `ns stop` ends it. |
| job | One task or command you started. It has a short id and a log. |
| engine | The agent program: Claude Code (default) or Kiro. |
| fork | Your own copy of a GitHub repository. Agents push to your fork, never to `main`. |
| `agent/*` branch | The branch an agent pushes its work to. You review it and open the pull request. |
| Bedrock model access | The switch in the AWS console that allows Claude models in your account. |
| guard | The hook that blocks risky agent actions. See [what the guard blocks](user-guide.md#what-the-guard-blocks-and-what-to-do-instead). |

## The first three `ns doctor` fixes

1. **`[FAIL] AWS login`**: the session expired. Run `aws sso login --profile NAME` (or fix your access keys), then `ns doctor` again.
2. **Base stack not found**: nobody ran `ns admin deploy-base` in this account and Region. On your own, run the lead steps above. In a team, ask your lead.
3. **Claude model access denied**: open the AWS console, Amazon Bedrock, Model access, and enable the Anthropic models. The runtime role comes from `ns upgrade`.

Every other `fix:` line is explained in the [troubleshooting guide](troubleshooting.md#ns-doctor-output).
