# Architecture Deep Dive

![Architecture Diagram](./media/architecture.png)

> Editable source: [`media/architecture.drawio`](media/architecture.drawio)

## Walkthrough

The numbers match the numbered steps in the diagram.

1. **Developer sign-in.** Developers sign in with **AWS IAM Identity Center** (`aws sso login`). `kr` signs every request with those short-lived credentials (SigV4); it never stores a password or key of its own.
2. **Local changes.** `kr exec` packages your working tree, including uncommitted files, as a git bundle and uploads it to the `exchange/<name>/` prefix of the shared **Amazon S3** bucket. The developer's role can write only under its own prefixes.
3. **Runtime shell.** `kr` wakes the developer's session on **Amazon Bedrock AgentCore Runtime** and opens its runtime shell over a WebSocket. Each session is one microVM that runs in the private subnets of the **VPC**. Jobs run in tmux, so they keep going when the connection drops.
4. **Keys.** Jobs fetch the Kiro key and the GitHub token on demand from the **AgentCore Token Vault**, which keeps them in **AWS Secrets Manager**. The runtime's **AWS IAM** role can read only that developer's two secrets, and the keys are never written to disk.
5. **Outbound traffic.** The runtime reaches GitHub, Kiro, package registries and AWS APIs through one shared **NAT gateway** and the **internet gateway**. Nothing can connect in.
6. **Job logs and files.** Job specs, logs and saved files go to **Amazon S3 Files**, mounted at `/mnt/s3files` through the developer's own access point and stored in the same bucket under `agents/users/<name>/`. `kr logs` reads them back in numbered, checksummed blocks and asks again for any block that a dropped connection lost.
7. **Downloads.** `kr fetch` packs the requested files into an archive in the `exchange/` prefix. `kr` downloads it and deletes it.
8. **Image build.** `kr admin build-image` uploads the source of `kiro/` to the bucket's `build/` prefix. **AWS CodeBuild** builds the arm64 image and pushes it to **Amazon ECR**, which scans it on push.
9. **Image pull.** The runtime pulls the image when a session starts. The latest tag is published in an **AWS Systems Manager** Parameter Store parameter, and `kr upgrade` moves a developer to it.
10. **Setup.** `kr admin deploy-base` and `kr onboard` deploy **AWS CloudFormation** stacks: one shared base stack (VPC, bucket, file system, registry, build project) and one stack per developer (access point, IAM role, runtime). **Amazon CloudWatch** receives the VPC flow logs for rejected traffic, the build logs and the runtime logs, which `kr onboard` and `kr upgrade` keep for 30 days.

For the VPC layout, subnets and routes, see the network diagram in the [Security Guide](security-guide.md#network).
## kr: how it works

```
Your laptop                          AWS (one account, one Region)
kr exec / run / attach  ──────────►  your runtime (one microVM per session, 2-8 vCPU, 8-32 GB)
   │                                   ├─ kr-remote runs each job in tmux (survives disconnects)
   │  kr exec: git bundle of your      ├─ workspaces on the microVM's local disk (fast)
   └─ working tree via S3 ──────────►  ├─ job logs on your private folder of the shared storage
                                       ├─ Kiro key and GitHub token from Token Vault on demand
                                       └─ outbound only, through the shared NAT gateway
```

- **Sessions.** Your jobs share one session (one microVM) until it ends: after the idle timeout (1 hour by default, set with `kr onboard --idle-timeout`), after 8 hours, or when you run `kr stop`. A running job keeps its session alive, but a job is stopped after 8 hours (exit code 124; `KR_JOB_TIMEOUT` on the runtime changes it). `--new-session` starts a separate microVM. Finished job folders older than 30 days are deleted from your storage folder.
- **`kr exec` sends your working tree.** `kr` builds a git snapshot of the files as they are now: committed work, uncommitted changes and untracked files that aren't git-ignored. Your branch, index and files aren't touched. The command runs in the same subfolder of the repository that you started it from. It sends only what the runtime can't fetch from GitHub itself. For private repositories your token can't read, or for shallow clones, it falls back automatically to the full history, and then to the files alone.
- **Fast repeat runs.** `kr exec` reuses one workspace per repository within a session, and keeps `node_modules`, `.venv` and `venv` between runs. The first run needs your install step (`kr exec "npm ci && npm test"`); later runs can skip it. Two `kr exec` jobs on the same repository run in parallel, but the second gets a fresh workspace without the cached dependencies.
- **`kr run` works on GitHub, not your local files.** Each task gets its own git worktree, checked out at the latest upstream default branch (`--base` to pick another). The agent pushes to your fork: `origin` is `https://github.com/<you>/<repo>`, and `upstream` is the original repository. Several `kr run` tasks can run at once. A worktree lives on the session's disk, so the agent commits and pushes before it finishes.
- **Tools in the image.** Node.js 26, git, tmux, Playwright CLI with Chromium, and [uv](https://docs.astral.sh/uv/) for Python. Any Python version works per project: uv reads `.python-version` or `requires-python` and downloads that version without root, for example `kr exec "uv run pytest"`. The system Python 3.9 is reserved for kr's own scripts, which run from a dedicated virtual environment (`/opt/kr`) that ignores packages installed into `~/.local`, so a project's `pip install` can't break kr. uv downloads a project's Python version once per session, which takes a few seconds.
- **Isolation.** Each developer has their own runtime, IAM role, Token Vault keys and storage folder (`/mnt/s3files`, mapped to `users/<name>/` in the shared bucket). The runtime role can read only its own keys and folders. It has no permission to deploy or change AWS resources.
- **Steering.** The image carries `kiro/steering/agent.md` plus any organization standards a lead copies into `kiro/steering/` before building, and Kiro also reads the repository's own `.kiro/steering/`. Screenshots and other files the agent saves under `/mnt/s3files` survive the session; download them with `kr fetch /mnt/s3files/screenshots/<branch>`.

**Costs.** The shared NAT gateway costs about US$35/month for the whole team. Each session bills its baseline (2 vCPU / 8 GB with the default size) per second while it's alive, plus bursts above it; see [AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/). `kr stop` ends the bill right away. S3, ECR and CodeBuild add a few dollars a month. Kiro usage is billed to your Kiro account.

**AWS permissions.** `kr onboard`, `kr upgrade` and `kr offboard` create CloudFormation stacks with an IAM role, AgentCore resources and Token Vault keys. Everyday commands need `bedrock-agentcore:InvokeAgentRuntime` and the runtime shell and stop actions on your runtime, `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on `exchange/<name>/*` in the shared bucket, and read access to your stack and the `/<prefix>/agent-image-uri` SSM parameter.

**Security notes.** [Security Guide](security-guide.md) lists what the kr templates enforce and what is only recommended.


## Legacy architecture (one shared runtime)


```
Your machine                          AWS Cloud (<YOUR_REGION>)
─────────────                         ────────────────────────
connect.py ──WebSocket PTY──►  AgentCore Runtime (microVM)
                                    │
                                    ├─ Fetches KIRO_API_KEY from Token Vault
                                    ├─ git fetches GITHUB_PAT from Token Vault on demand
                                    │  (credential helper, never written to disk)
                                    └─ Runs kiro-cli headless
```
