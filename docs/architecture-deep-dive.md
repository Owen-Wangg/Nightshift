# Architecture Deep Dive

![Architecture Diagram](./media/architecture.png)

> Editable source: [`media/architecture.drawio`](media/architecture.drawio)

### Resource map (Mermaid, checked against the templates)

The diagram below is generated from `docs/media/architecture.mmd` and is the same text. Each `%% cfn:` line in it names a logical id and type in `base.yaml` or `developer.yaml`; `kr/tests/test_demo_architecture_diagram.py` fails if a named resource is missing or has another type, and if this block drifts from the file. The Token Vault is shown without a `cfn:` line on purpose: `ns onboard` creates the keys through the AgentCore API, not CloudFormation.

```mermaid
flowchart LR
  %% Source of truth: kr/src/nightshift/templates/base.yaml and developer.yaml.
  %% Each `%% cfn: <template>:<LogicalId>:<Type>` line is checked against the template by
  %% kr/tests/test_demo_architecture_diagram.py. Nodes with no cfn line are not template resources.
  Dev["Developer laptop<br/>ns CLI (SigV4, IAM Identity Center)"]

  subgraph Dev_stack["One stack per developer (developer.yaml)"]
    RT["AgentCore Runtime<br/>one microVM per session"]
    %% cfn: developer.yaml:Runtime:AWS::BedrockAgentCore::Runtime
    ROLE["Runtime IAM role"]
    %% cfn: developer.yaml:RuntimeRole:AWS::IAM::Role
    AP["S3 Files access point<br/>agents/users/name"]
    %% cfn: developer.yaml:AccessPoint:AWS::S3Files::AccessPoint
    BUD["AWS Budgets x2, optional"]
    %% cfn: developer.yaml:CostBudget:AWS::Budgets::Budget
    %% cfn: developer.yaml:BedrockBudget:AWS::Budgets::Budget
    SNS["SNS alert topic"]
    %% cfn: developer.yaml:CostAlertTopic:AWS::SNS::Topic
    ALM["CloudWatch alarms x2<br/>runtime memory use"]
    %% cfn: developer.yaml:RuntimeActivityAlarm:AWS::CloudWatch::Alarm
    %% cfn: developer.yaml:RuntimeActivityHourlyAlarm:AWS::CloudWatch::Alarm
  end

  subgraph Base_stack["Shared base stack (base.yaml)"]
    S3[("S3 bucket<br/>exchange/, build/, agents/")]
    %% cfn: base.yaml:Bucket:AWS::S3::Bucket
    FS["S3 Files file system<br/>+ 2 mount targets"]
    %% cfn: base.yaml:FileSystem:AWS::S3Files::FileSystem
    %% cfn: base.yaml:MountTarget1:AWS::S3Files::MountTarget
    %% cfn: base.yaml:MountTarget2:AWS::S3Files::MountTarget
    VPC["VPC, 2 public + 2 private subnets"]
    %% cfn: base.yaml:VPC:AWS::EC2::VPC
    NAT["NAT gateway"]
    %% cfn: base.yaml:NatGateway:AWS::EC2::NatGateway
    IGW["Internet gateway"]
    %% cfn: base.yaml:InternetGateway:AWS::EC2::InternetGateway
    EP["S3 gateway endpoint"]
    %% cfn: base.yaml:S3GatewayEndpoint:AWS::EC2::VPCEndpoint
    FL["VPC flow logs"]
    %% cfn: base.yaml:FlowLog:AWS::EC2::FlowLog
    CB["CodeBuild project<br/>builds the arm64 image"]
    %% cfn: base.yaml:ImageBuild:AWS::CodeBuild::Project
    ECR["ECR repository"]
    %% cfn: base.yaml:ImageRepository:AWS::ECR::Repository
  end

  TV["AgentCore Token Vault<br/>GitHub token, Kiro key<br/>(created by ns onboard, not CloudFormation)"]
  EXT["GitHub, Amazon Bedrock / Kiro,<br/>package registries"]

  Dev -- "ns exec: git bundle" --> S3
  Dev -- "wake session, runtime shell (WebSocket)" --> RT
  Dev -- "ns fetch: download archive" --> S3
  Dev -- "ns admin build-image: build/*.zip" --> S3
  S3 --> CB --> ECR
  ECR -- "image pull at session start" --> RT
  RT --- ROLE
  RT -- "NFS 2049 via mount targets" --> FS
  FS --- AP
  FS <--> S3
  RT -- "keys on demand" --> TV
  RT --> NAT --> IGW --> EXT
  RT -- "bundles, archives" --> EP --> S3
  VPC --- FL
  BUD --> SNS
  ALM --> SNS
```

## Walkthrough

The numbers match the numbered steps in the diagram.

1. **Developer sign-in.** Developers sign in with **AWS IAM Identity Center** (`aws sso login`). `ns` signs every request with those short-lived credentials (SigV4); it never stores a password or key of its own. Any other AWS credentials that can call the same APIs (such as an IAM user profile) work too.
2. **Local changes.** `ns exec` packages your working tree, including uncommitted files, as a git bundle and uploads it to the `exchange/<name>/` prefix of the shared **Amazon S3** bucket. `ns admin build-image` uploads the image source to the `build/` prefix the same way. The runtime's role can reach only that developer's prefixes. The templates do not restrict the developer's own AWS login, which needs `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on `exchange/<name>/*` (see AWS permissions below).
3. **Runtime shell.** `ns` wakes the developer's session on **Amazon Bedrock AgentCore Runtime** and opens its runtime shell over a WebSocket. Each session is one microVM that runs in the private subnets of the **VPC**. Jobs run in tmux, so they keep going when the connection drops.
4. **Keys.** Jobs fetch the GitHub token and, for the Kiro engine, the Kiro key on demand from the **AgentCore Token Vault**, which keeps them in **AWS Secrets Manager**. `ns onboard` stores them there through the AgentCore API; CloudFormation does not create them. The runtime's **AWS IAM** role can read only that developer's own secrets (the GitHub token, and the Kiro key if the developer uses Kiro), and the keys are never written to disk. The git credential helper hands out the GitHub token only for the repositories of the jobs on that microVM (`origin` and `upstream` of each job's workspace; one list per microVM that only grows while the session lives); other repositories get no token.
5. **Outbound traffic.** The runtime reaches GitHub, the engine's service (Amazon Bedrock for Claude, Kiro for Kiro), package registries and AWS APIs through one shared **NAT gateway** and the **internet gateway**. Nothing can connect in.
6. **Job logs and files.** Job specs, logs and saved files go to **Amazon S3 Files**, mounted at `/mnt/s3files` over NFS (port 2049) through the S3 Files mount targets in the private subnets and the developer's own access point and stored in the same bucket under `agents/users/<name>/`. `ns logs` reads them back in numbered, checksummed blocks and asks again for any block that a dropped connection lost.
7. **Downloads.** `ns fetch` makes the runtime pack the requested files into an archive in the `exchange/` prefix of the bucket. `ns` then downloads the archive from S3 directly and deletes it.
8. **Image build.** `ns admin build-image` uploads the files the Dockerfile copies to `build/<random id>.zip` in the bucket (one key per build). **AWS CodeBuild** builds the arm64 image and pushes it to **Amazon ECR**, which scans it on push.
9. **Image pull.** The runtime pulls the image when a session starts. After its last push succeeds, the CodeBuild project writes the new `build-<number>` image URI to the **AWS Systems Manager** Parameter Store parameter `/<prefix>/agent-image-uri` (its role may write only that parameter, and a build never moves it to a lower number); `ns admin build-image` repeats the write only when the parameter is missing or older. `ns onboard` and `ns upgrade` read it to point a developer's runtime at the latest build.
10. **Setup.** `ns admin deploy-base` and `ns onboard` deploy **AWS CloudFormation** stacks: one shared base stack (VPC, bucket, file system, registry, build project) and one stack per developer (access point, IAM role, runtime). With `ns onboard --monthly-budget` and a budget alert email, the developer stack also creates two **AWS Budgets** budgets (one on the `Owner` tag, one on Amazon Bedrock), an **Amazon SNS** topic and two CloudWatch alarms on runtime memory use (daily and hourly). These only send email. **Amazon CloudWatch** receives the VPC flow logs for rejected traffic, the build logs and the runtime logs. The base stack keeps the flow and build logs for `LogRetentionDays` (default 30), and `ns onboard` and `ns upgrade` set 30 days on the runtime logs.

For the VPC layout, subnets and routes, see the network diagram in the [Security Guide](security-guide.md#network).
## kr: how it works

```
Your laptop                          AWS (one account, one Region)
ns exec / run / attach  ──────────►  your runtime (one microVM per session, default 2 vCPU / 8 GB, bursts to 8 vCPU / 32 GB)
   │                                   ├─ kr-remote runs each job in tmux (survives disconnects)
   │  ns exec: git bundle of your      ├─ workspaces on the microVM's local disk (fast)
   └─ working tree via S3 ──────────►  ├─ job logs on your private folder of the shared storage
                                       ├─ GitHub token (and Kiro key) from Token Vault on demand
                                       └─ outbound only, through the shared NAT gateway
```

- **Sessions.** Your jobs share one session (one microVM) until it ends: after the idle timeout (1 hour by default, set with `ns onboard --idle-timeout`), after 8 hours, or when you run `ns stop`. A running job keeps its session alive, but a job is stopped at its time limit (exit code 124): 7 h 30 min by default. When a job exits, anything it left running in its process group is stopped too. The developer stack sets it as `KR_JOB_TIMEOUT` (`JobTimeoutSeconds`) for `kr-remote`; `kr-remote` copies it from the runtime environment (PID 1) at start. `--new-session` starts a separate microVM. Finished job folders older than 30 days are deleted from your storage folder.
- **`ns exec` sends your working tree.** `ns` builds a git snapshot of the files as they are now: committed work, uncommitted changes and untracked files that aren't git-ignored (except new files that look like secrets, such as `.env`, `*.pem`, `*.key`, `id_*` keys, `.netrc`, `*.p12`, `token.txt`, `*-key.json` and `firebase-adminsdk-*.json`, files that contain a private-key header, an AWS access key ID or a GitHub token (the whole file is scanned, text or binary), `.docker/config.json` (the rest of `.docker/` is sent), and new files over 10 MB, which are listed and skipped even if you staged them; files already in HEAD are sent, and a modified tracked file with a secret-looking name is sent with a warning). The bundle is built in a private temporary folder named `kr-bundle-*`, and `ns` reads your remotes from `git config`, so `url.<base>.insteadOf` rewrites do not apply to them. Your branch, index and files aren't touched. The command runs in the same subfolder of the repository that you started it from. It sends only what the runtime can't fetch from GitHub itself: with a clean tree whose HEAD is already on a remote-tracking branch that is just the commit id, with no bundle (the runtime fetches it, and an older image or an unfetchable commit falls back to the bundle). For private repositories your token can't read, or for shallow clones, it falls back automatically to the full history, and then to the files alone.
- **Fast repeat runs.** `ns exec` reuses one workspace per repository within a session, and keeps `node_modules`, `.venv` and `venv` between runs. The first run needs your install step (`ns exec "npm ci && npm test"`); later runs can skip it. Two `ns exec` jobs on the same repository run in parallel, but the second gets a fresh workspace without the cached dependencies.
- **`ns run` works on GitHub, not your local files.** Each task gets its own git worktree, checked out at the latest upstream default branch (`--base` to pick another). The agent pushes to your fork: `origin` is `https://github.com/<you>/<repo>`, and `upstream` is the original repository. Several `ns run` tasks can run at once. A worktree lives on the session's disk, so the agent commits and pushes before it finishes. It is removed 2 hours after the job ended (at the next job start); `ns resume` rebuilds it from the saved work.
- **Tools in the image.** Node.js 24 LTS with npm, TypeScript and ts-node, git, the AWS CLI v2 (`aws`), the AWS CDK CLI (`cdk`), gcc, g++, make, zip, jq, tmux, Playwright CLI with Chromium, and [uv](https://docs.astral.sh/uv/) with Python 3.12 preinstalled. The machine is arm64 and runs as the user `agent` without `sudo`. Docker, Java, Go, Rust and `gh` are not installed. Other Python versions work per project: uv reads `.python-version` or `requires-python` and downloads that version without root, for example `ns exec "uv run pytest"`. The system Python 3.9 is reserved for Nightshift's own scripts, which run from a dedicated virtual environment (`/opt/kr`) that ignores packages installed into `~/.local`, so a project's `pip install` can't break ns. uv downloads a project's Python version once per session, which takes a few seconds.
- **Engines.** `ns run` and `ns resume` jobs run Claude Code on Amazon Bedrock (the default, signed with the runtime role) or kiro-cli (with the Kiro key). `run.sh` has one set of steps per engine and chooses with one `case`. See [Choosing an engine](user-guide.md#choosing-an-engine).
- **Guard layer.** Kiro jobs start as `kiro-cli chat --agent kr-guard`; Claude jobs get the same hook through Claude Code's managed settings. A `preToolUse` hook from `/opt/kr/guard` (root-owned in the image, copied into `~/.kiro/agents` at each launch) blocks pushes to `main`/`master`/`develop`, force pushes, git config that hides or redirects a push, writes to Nightshift's own files and `.github/workflows` edits, and with `--protect-tests` edits to existing test files. It is a heuristic safety net that a determined agent can bypass, not a hard control. See the [Security Guide](security-guide.md#guard-layer-for-jobs).
- **Isolation.** Each developer has their own runtime, IAM role, Token Vault keys and storage folder (`/mnt/s3files`, mapped to `users/<name>/` in the shared bucket). The runtime role can read only its own keys and folders. It has no permission to deploy or change AWS resources. With the optional `ns onboard --aws-access view`, the role also gets the AWS managed `ViewOnlyAccess` policy (list and describe calls), so `aws` and `cdk` can read resource names and configuration but never change anything. The default is `none`. See the [Security Guide](security-guide.md#aws-access-in-the-session).
- **Steering.** The image carries `kiro/steering/agent.md` and `agent-tools.md`, and, when a lead passed `--team-steering` to `ns admin build-image`, the team's own files. Both engines get the same instructions. Kiro also reads the repository's own `.kiro/steering/`. See the [team steering bundle](modification-guide.md#team-steering-bundle). Screenshots and other files the agent saves under `/mnt/s3files` survive the session; download them with `ns fetch /mnt/s3files/screenshots/<branch>`. A branch such as `agent/foo` gives the nested path `screenshots/agent/foo`, and the agent must create that folder first. `/mnt/s3files` is missing if the session started without the shared file system (`ns doctor` checks this).

**Costs.** The shared NAT gateway is the main fixed cost for the whole team (see [Amazon VPC pricing](https://aws.amazon.com/vpc/pricing/); this guide gives no figures). Each session bills its baseline (2 vCPU / 8 GB with the default size) per second while it's alive, plus bursts above it; see [AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/). `ns stop` ends the bill right away. S3, ECR and CodeBuild add a few dollars a month. Claude usage is billed to your AWS account (Amazon Bedrock) and Kiro usage to your Kiro account.

**AWS permissions.** `ns onboard`, `ns upgrade` and `ns offboard` create CloudFormation stacks with an IAM role, AgentCore resources and Token Vault keys. Everyday commands need `bedrock-agentcore:InvokeAgentRuntime` and the runtime shell and stop actions on your runtime, `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on `exchange/<name>/*` in the shared bucket, and read access to your stack and the `/<prefix>/agent-image-uri` SSM parameter.

**Security notes.** [Security Guide](security-guide.md) lists what the ns templates enforce and what is only recommended.
