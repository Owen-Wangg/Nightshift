# Architecture Deep Dive

```mermaid
flowchart LR
  subgraph laptop[Your laptop]
    kr[kr CLI]
  end
  subgraph aws[AWS account, one Region]
    s3[(S3 bucket)]
    s3f[S3 Files file system<br/>mounted at /mnt/s3files<br/>one access point per developer]
    subgraph vpc[VPC, private subnets, one shared NAT gateway]
      rt[AgentCore runtime<br/>one microVM per session]
    end
    tv[Token Vault<br/>Kiro key, GitHub token]
    ecr[ECR agent image]
    cb[CodeBuild]
  end
  gh[GitHub]
  kr -- "runtime shell (WebSocket)" --> rt
  kr -- "exec bundles, fetched files<br/>(exchange/)" --> s3
  rt -- "bundles, fetch archives" --> s3
  rt -- "job logs, saved files" --> s3f --> s3
  rt -- "keys on demand" --> tv
  rt -- "fork pushes, upstream fetches" --> gh
  cb --> ecr --> rt
```

> **Note:** this Mermaid diagram stands in for the draw.io diagram with AWS icons that the documentation standard asks for. The editable draw.io source is still to be added as `docs/media/architecture.drawio`.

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
