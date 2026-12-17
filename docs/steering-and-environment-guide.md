# **Kiro on Amazon Bedrock AgentCore**

# **Steering Files and Environment Configuration Guide**

## **Introduction**

This document explains the importance of **Kiro steering files** and **environment variables** when running Kiro as a hosted coding agent through Amazon Bedrock AgentCore.

Amazon Bedrock AgentCore provides the runtime environment where Kiro can execute long-running development tasks without depending on a developer’s local machine. However, the effectiveness of Kiro depends heavily on two additional components:

1. **Steering files** — provide Kiro with project knowledge, development standards, and instructions.  
2. **Environment variables** — provide Kiro with the configuration and authentication required to interact with external systems.

Together, these components create a consistent, secure, and reliable development environment.

> **Engines.** This guide is written around Kiro, one of the two engines `ns` runs. The other, Claude Code on Amazon Bedrock (the default), receives the same steering instructions (always-on files in its system prompt, manual files listed for it to read on demand) and needs no API key, because it signs in with the runtime's IAM role. Only Kiro reads a repository's own steering folder and Kiro settings; Claude Code jobs ignore the repository's Kiro and Claude settings and MCP servers and get only its `CLAUDE.md` and `AGENTS.md`, as project notes (the Kiro engine receives them in its prompt too). Per-project context for a Claude job goes in `CLAUDE.md`, `AGENTS.md` or the prompt. See [Choosing an engine](user-guide.md#choosing-an-engine).

> **How this repository (`ns`) does it.** The sections on environment variables are general background. In `ns`, you do not set `GITHUB_TOKEN`, `KIRO_API_KEY` or `AWS_PROFILE` in the runtime. `ns onboard` and `ns keys` store the GitHub token (and the Kiro key, if you use Kiro) in AgentCore Token Vault, and the runtime fetches them on demand with its IAM role. The runtime's AWS permissions come from that role (`--aws-access none|view`), not from a profile. The runtime's own settings (`AWS_REGION`, `GITHUB_USERNAME`, `NS_BUCKET` and similar) come from `developer.yaml`. See the [Security Guide](security-guide.md) and the [Architecture Deep Dive](architecture-deep-dive.md).

---

# **1\. Understanding the Role of AgentCore and Kiro**

## **Amazon Bedrock AgentCore Runtime**

AgentCore provides the hosted execution environment where Kiro runs.

The runtime provides:

* Persistent execution environment  
* Compute resources  
* Session management  
* Access to required tools  
* Secure configuration management  
* Connection to external services

The purpose of AgentCore is to remove limitations from local development environments by allowing Kiro to continue working on long-running tasks even when a developer is no longer connected.

Examples:

* Large codebase analysis  
* Multi-file feature development  
* Infrastructure changes  
* Refactoring tasks  
* Test generation  
* Documentation updates

---

## **Kiro CLI**

Kiro operates as the coding agent inside the AgentCore environment.

Kiro is responsible for:

* Understanding project requirements  
* Analyzing existing code  
* Making code changes  
* Running development commands  
* Creating implementation plans  
* Assisting with debugging

However, Kiro requires additional context and configuration to work effectively.

This is provided through steering files and environment variables.

---

# **2\. Kiro Steering Files**

## **What Are Steering Files?**

Steering files are persistent instructions that guide Kiro during development sessions.

They provide Kiro with information that would normally be shared with a new developer joining a project.

Examples of information provided through steering files:

* Application purpose  
* Architecture decisions  
* Coding standards  
* Testing requirements  
* AWS guidelines  
* Security practices

Without steering files, Kiro must infer project behavior from the codebase alone. This can result in:

* Incorrect assumptions  
* Inconsistent implementations  
* Unnecessary changes  
* Ignoring project-specific requirements

With steering files, Kiro starts each session with a clear understanding of how the project should be developed.

### **Inclusion modes and context cost**

Every steering file with `inclusion: always` is sent on every turn. In this image `agent.md` uses it. A team's own files (added with `ns admin build-image --team-steering DIR`, see the [Modification Guide](modification-guide.md#team-steering-bundle)) stay always-on only if their front matter says `inclusion: always`; the Dockerfile sets every other team file to `inclusion: manual`, so it is not loaded unless the agent opens it. Keep domain guidance out of the always-on mode.

Measured with kiro-cli 3.8.1 in headless mode (`kiro-cli chat --no-interactive`, a throwaway `HOME`, a codeword in each file, one to three runs per row):

| Front matter | Result |
| --- | --- |
| `inclusion: auto` with `name` and `description` | Codeword in context for an unrelated task (`2+2`) and for a CDK task. Not selective. |
| `inclusion: fileMatch` (`**/*stack*.ts`, `cdk.json` present, `lib/my-stack.ts` read by the agent) | Codeword not in context, also after the agent read the matching file. |
| `inclusion: manual` | Not loaded for an unrelated task. |
| `inclusion: manual`, plus a line in an always file telling the agent to `fs_read` it | Not read for `2+2`. Read by the agent for a CDK task. |

So headless, `auto` loads the file every turn and `fileMatch` did not fire. The image therefore uses `manual` files plus the "On-demand steering" list in `agent.md`. Team files follow the same split, so the agent reads the ones that match the task. The image build (`kiro/Dockerfile`) sets every team file to `inclusion: manual` unless its front matter says `inclusion: always`, and your source files are not changed. To keep a team file always-on, put `inclusion: always` in its front matter.

---

# **3\. Recommended Steering File Structure**

A recommended project structure (for the Kiro engine; for Claude put the same content in the repository's `CLAUDE.md` or `AGENTS.md`):

.kiro/  
└── steering/  
    ├── project-context.md  
    ├── architecture.md  
    ├── coding-standards.md  
    ├── testing.md  
    ├── aws-guidelines.md  
    └── security.md

Each file should provide focused instructions rather than one large document containing every rule.

---

# **4\. Steering File Guidelines**

## **project-context.md**

Purpose:

Provide Kiro with an understanding of the application.

Include:

* Application purpose  
* Main users  
* Important features  
* Repository structure  
* Key terminology

Example:

\# Project Context

This application provides an AI-assisted document analysis platform.

Repository structure:

frontend/  
\- User interface

backend/  
\- API services and business logic

infrastructure/  
\- AWS CDK infrastructure

---

# **architecture.md**

Purpose:

Explain how the system is designed.

Include:

* AWS services  
* Application components  
* Infrastructure patterns  
* Data flow  
* Important architectural decisions

Example:

\# Architecture Guidelines

Infrastructure is managed using AWS CDK.

All AWS changes must be implemented through CDK.

Do not manually modify AWS resources.

This prevents Kiro from creating resources or making changes outside the established deployment process.

---

# **coding-standards.md**

Purpose:

Define how Kiro should write code.

Include:

* Programming conventions  
* Formatting requirements  
* Naming conventions  
* Preferred libraries  
* Error handling practices

Example:

\# Coding Standards

When implementing changes:

\- Follow existing patterns.  
\- Avoid unnecessary dependencies.  
\- Include appropriate error handling.  
\- Add tests for new functionality.  
\- Document significant changes.

---

# **testing.md**

Purpose:

Define how Kiro should validate changes.

Example:

\# Testing Requirements

Before completing a task:

1\. Run existing tests.  
2\. Add tests for new functionality.  
3\. Validate changes locally.  
4\. Confirm existing functionality is not broken.

---

# **aws-guidelines.md**

Purpose:

Provide AWS-specific development rules.

Example:

\# AWS Guidelines

Follow these requirements:

\- Use AWS CDK for infrastructure changes.  
\- Avoid hardcoded account information.  
\- Follow least privilege access.  
\- Never commit credentials.

---

# **security.md**

Purpose:

Ensure Kiro follows security expectations.

Include:

* Credential handling  
* Data protection requirements  
* Dependency management  
* Access control expectations

Example:

\# Security Guidelines

Never:

\- Commit secrets.  
\- Store credentials in source code.  
\- Disable security controls to solve issues.

---

# **5\. Environment Variables**

## **Purpose of Environment Variables**

Environment variables provide Kiro with configuration and authentication information required during execution.

They allow sensitive information to be provided to the AgentCore runtime without storing it in source control.

Environment variables may contain:

* AWS configuration  
* GitHub authentication  
* Kiro authentication  
* Application settings

---

# **6\. Required Environment Variables**

## **AWS Configuration**

Example:

AWS\_PROFILE=kiro-agent  
AWS\_REGION=ca-central-1

Purpose:

Allows Kiro to interact with AWS resources using the correct identity and region.

Used for:

* AWS CLI commands  
* CDK operations  
* Infrastructure validation  
* AWS service interactions

---

# **AWS Authentication**

Developers should authenticate using AWS SSO or IAM roles.

Example:

aws sso login \--profile kiro-agent

Verify access:

aws sts get-caller-identity

Expected result:

* Correct AWS account  
* Correct IAM role  
* Correct permissions

---

# **GitHub Authentication**

Kiro requires repository access for:

* Cloning repositories  
* Reading source code  
* Creating branches  
* Committing changes  
* Pushing updates

Example:

GITHUB\_TOKEN=\<token\>

The token should:

* Be stored securely.  
* Have only required permissions.  
* Never be committed to the repository.

Recommended permissions:

Repository Contents:  
Read / Write

Pull Requests:  
Read / Write

---

# **Kiro Authentication**

When Kiro runs inside a hosted AgentCore environment, it may require API authentication rather than interactive browser authentication.

Example:

KIRO\_API\_KEY=\<api-key\>

Purpose:

Allows Kiro CLI to authenticate inside a headless cloud environment.

Important distinction:

| Credential | Purpose |
| ----- | ----- |
| AWS credentials | Access AWS resources |
| GitHub token | Access repositories |
| Kiro API key | Authenticate Kiro itself |

---

# **7\. Secure Environment Variable Management**

Never store secrets in:

❌ Source code  
❌ Git repositories  
❌ Steering files  
❌ Docker images  
❌ Committed .env files

Recommended storage methods:

* AgentCore runtime configuration  
* AWS Secrets Manager  
* Secure parameter storage  
* IAM-based authentication

---

# **8\. Kiro AgentCore Session Startup Flow**

A typical session follows this process:

Developer starts session  
          |  
          ↓  
AgentCore runtime starts  
          |  
          ↓  
Environment variables loaded  
          |  
          ↓  
AWS authentication available  
          |  
          ↓  
GitHub authentication available  
          |  
          ↓  
Repository loaded  
          |  
          ↓  
Kiro reads steering files  
          |  
          ↓  
Kiro begins development tasks

---

# **9\. Validating a New Environment**

Before assigning development tasks, verify:

## **Steering Files**

Ask Kiro:

"Explain this repository and summarize the architecture based on the available steering files."

Confirm:

* Correct project understanding  
* Correct architecture knowledge  
* Correct development expectations

---

## **AWS Access**

Run:

aws sts get-caller-identity

Confirm:

* Correct account  
* Correct role  
* Correct permissions

---

## **Repository Access**

Run:

git fetch

Confirm:

* Repository access works  
* Branch operations work correctly

---

# **10\. Best Practices Summary**

A successful Kiro AgentCore environment requires:

| Component | Purpose |
| ----- | ----- |
| AgentCore Runtime | Provides cloud execution environment |
| Kiro CLI | Performs coding tasks |
| Steering Files | Provide project knowledge and rules |
| Environment Variables | Provide configuration and authentication |
| AWS Profile | Provides AWS access |
| GitHub Token | Provides repository access |

---

# **11\. Connecting to Kiro AgentCore Using Python**

## **Overview**

In addition to interacting with Kiro through the command line, developers can connect to the AgentCore runtime programmatically using Python.

A Python integration can be used to:

* Start Kiro sessions automatically.  
* Send tasks to the hosted agent.  
* Maintain session state.  
* Resume previous work.  
* Configure session duration and runtime behavior.

This allows applications, internal tools, or developer workflows to interact with Kiro without requiring a developer to manually start each session.

---

# **Session Management**

## **Session IDs**

Each Kiro AgentCore session is assigned a unique session identifier.

The session ID allows developers to:

* Track active agent sessions.  
* Send additional requests to an existing session.  
* Resume previous work.  
* Maintain context across multiple interactions.

Example workflow:

Create Session  
      |  
      ↓  
Receive Session ID  
      |  
      ↓  
Store Session ID  
      |  
      ↓  
Send additional tasks using same Session ID  
      |  
      ↓  
Resume work later

A session ID should be stored externally rather than inside source code.

Recommended storage options:

* Database records  
* Secure session storage  
* Application state management  
* Temporary cache systems

---

# **Python Connection Example**

`ns` itself is the reference client. It uses `boto3` and the `bedrock-agentcore` package, and there is no `agentcore` package with an `AgentCoreClient`. A session is created implicitly the first time you invoke the runtime with a new `runtimeSessionId`:

import uuid  
import boto3

client \= boto3.client("bedrock-agentcore", region\_name="ca-central-1")

session\_id \= f"ns-example-{uuid.uuid4().hex}"  \# 33 characters or more

\# Starts (or wakes) the session's microVM  
client.invoke\_agent\_runtime(  
    agentRuntimeArn="\<runtime ARN\>",  
    runtimeSessionId=session\_id,  
    payload=b"{}"  
)\["response"\].read()

\# Ends it; idle sessions also end after the configured idle timeout  
client.stop\_runtime\_session(  
    agentRuntimeArn="\<runtime ARN\>",  
    runtimeSessionId=session\_id  
)

Commands and Kiro tasks run through the runtime shell (a WebSocket opened with the `bedrock-agentcore` package, see `ns/src/nightshift/remote.py`). Reusing the same `runtimeSessionId` reaches the same microVM until it ends.

---

# **Resuming Existing Sessions**

Reconnect with the stored session ID. While the session is alive, the same microVM answers. After it ends, the same ID starts a new, empty microVM, so work must be on shared storage (`/mnt/s3files`) or pushed to GitHub to survive. `ns` keeps the current session ID in its local state file.

---

# **Configuring Session Duration**

AgentCore sessions end after an idle timeout (`ns onboard --idle-timeout`, default 1 hour) and after a maximum lifetime (8 hours in `ns`). Plan work around those limits.

Short tasks:

10-30 minutes

Examples:

* Code explanations  
* Small bug fixes  
* Documentation updates

Long-running tasks:

1-8 hours

Examples:

* Large refactoring  
* Migration work  
* Infrastructure changes  
* Test generation

Session duration should balance:

* Task requirements  
* Cost management  
* Resource usage  
* Developer workflow

---

# **Recommended Session Practices**

## **Use Meaningful Session Tracking**

Store metadata alongside the session ID:

Example:

{  
  "session\_id": "abc123",  
  "developer": "developer-name",  
  "repository": "project-name",  
  "task": "authentication-refactor",  
  "created": "2026-07-14",  
  "expires": "2026-07-14T18:00:00"  
}

This makes it easier to manage multiple agent sessions.

---

## **Avoid Creating Unnecessary Sessions**

Creating a new session for every request removes the benefits of persistent context.

Prefer:

One session:  
\- Analyze problem  
\- Implement changes  
\- Run tests  
\- Review results

Instead of:

Session 1:  
Analyze

Session 2:  
Code

Session 3:  
Test

---

# **Security Considerations**

When managing sessions:

Do not expose:

* Session IDs publicly.  
* Authentication tokens.  
* Runtime credentials.

Session identifiers should be treated as sensitive because they provide access to an active agent context.

---

# **Example Developer Workflow**

A typical workflow:

1. Developer starts Kiro AgentCore session.  
2. Python application creates a session.  
3. Session ID is stored securely.  
4. Developer submits coding tasks.  
5. Kiro continues work using the existing session.  
6. Session expires based on configured timeout.

This enables Kiro to operate as a persistent development assistant rather than a single-use command tool.

# **Conclusion**

Amazon Bedrock AgentCore provides the environment for Kiro to operate as a persistent cloud-based coding agent. However, the quality and reliability of the experience depend on proper configuration.

Steering files ensure Kiro understands the project.

Environment variables ensure Kiro has the required access and configuration.

Together, they allow developers to use Kiro effectively while maintaining security, consistency, and engineering standards.

