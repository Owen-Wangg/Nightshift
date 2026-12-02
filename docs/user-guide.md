# User Guide

How to use `kr` from a developer's laptop. Setup is in the [Deployment Guide](deployment-guide.md).

## kr quick start

Your team lead has set up the account once (see [Setting up an account](deployment-guide.md#kr-setting-up-an-account-leads)). Then, on your laptop:

**1. Install** (needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and git; the repository is private, so git must be able to read it):

```bash
uv tool install "git+https://github.com/UBC-CIC/Kiro-AgentCore#subdirectory=kr"
```

**2. Get two keys:**

- A **Kiro API key** from [app.kiro.dev](https://app.kiro.dev). Your Kiro admin has to enable API keys, and they need a Pro+ plan.
- A **GitHub fine-grained token** on your own account. Limit it to the repositories the agent should push to (normally your forks), with Contents and Pull requests set to read and write, and everything else to no access.

**3. Set up your runtime** (about 5 minutes):

```bash
aws sso login --profile <PROFILE>
kr onboard --profile <PROFILE> --region <REGION>
```

`kr onboard` asks for both keys with hidden input and stores them in AgentCore Token Vault. It then deploys your own runtime and runs `kr doctor` to check everything. Your settings go in `~/.kiro-remote/config.json`.

**4. Use it** from inside any git repository:

| Command | What it does |
|---------|--------------|
| `kr exec "npm test"` | Runs a command on your **current local changes**, uncommitted ones included, and streams the output. No AI, no Kiro credits. Its exit code is the command's. |
| `kr exec "npm run build" --fetch dist` | Same, then downloads `dist/` into the current folder |
| `kr run "Fix the flaky login test"` | Gives Kiro a task in a fresh copy of the repository. Kiro pushes an `agent/*` branch to your fork and prints a link for opening the PR. |
| `kr resume "Also add a test"` | Follow-up in the same conversation (defaults to the last task; or `kr resume <job> "..."`) |
| `kr status` | Lists your recent jobs and their state |
| `kr logs [job]` | Follows a job's output (`--no-follow` to just print it) |
| `kr fetch <path> --job <job>` | Downloads files from a job's workspace, or from `/mnt/s3files/...` |
| `kr attach` | Live Kiro session in tmux. Detach with Ctrl+B then D, and reattach with `kr attach`. |
| `kr stop` | Ends the session now, so it stops billing |
| `kr doctor` | Checks the AWS login, runtime, image, keys and token expiry, and says what to fix |
| `kr keys` | Replaces your Kiro key and GitHub token (no redeploy) |
| `kr upgrade` | Moves your runtime to the latest agent image |
| `kr offboard` | Deletes your runtime and keys |
| `kr sh "ls /mnt/s3files"` | Runs a raw shell command on the microVM (debugging) |
| `kr admin deploy-base` / `kr admin build-image` | Account setup, done once by a lead (see the [Deployment Guide](deployment-guide.md)) |

Every command also takes `--bg` where it makes sense (start and return immediately). Closing the window, pressing Ctrl+C or losing the network never stops a job: watch it again with `kr logs`. Jobs are named by their last four characters, as shown by `kr status`.

## Browser testing

The image includes [Playwright CLI](https://github.com/microsoft/playwright-cli) and Chromium, so the agent can open a running app, click through flows and take screenshots. Google Chrome has no Linux arm64 build, so pass `--browser=chromium` to `playwright-cli open`. The steering file already tells the agent to.
