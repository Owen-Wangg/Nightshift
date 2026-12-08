# Modification Guide

How to change what the agent does and knows. The steering files are copied into the image, so changes need a rebuild: `kr admin build-image` then `kr upgrade`.

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Works fork-based: fetches from the upstream repo, pushes branches to your fork, and prints a compare link so you can open the PR yourself. It never merges.

`agent.md` uses the placeholders `<FORK_OWNER>` and `<UPSTREAM_OWNER>`. For `kr run` and `kr resume` jobs, `kr` fills them in: each task starts with a block named "Context for this task (from kr)" that names the repository, the upstream and fork remotes and the working directory. You do not need to edit `agent.md` for that.

`kiro/steering/project.example.md` is a template for your own defaults (repository, build and test commands). `project.md` and `project.example.md` are **not** copied into the image: `kiro/.dockerignore` and `kr admin build-image` leave them out, so the agent never sees them. Put project defaults in the prompt or in the repository's own `.kiro/steering/` instead. Organization standards you copy into `kiro/steering/` (for example `ubc-cic-*.md`) are git-ignored but are copied into the image, so they need a rebuild: `kr admin build-image`, then `kr upgrade`. In the image, all of them except `ubc-cic-production-safety.md` and `ubc-cic-security-best-practices.md` are set to `inclusion: manual`: the agent reads them on demand from the list in `agent.md`, they are not sent on every turn.

## Adding a tool to the image

1. Edit `kiro/Dockerfile` and install the tool. Pin its version with an `ARG` (and verify the download checksum where the vendor publishes one), as the other tools do. The machine is arm64.
2. Run `kr admin build-image` to build the image on CodeBuild.
3. Run `kr upgrade` to move your runtime to the new image, then `kr stop` so the next session starts from it. Other developers run `kr upgrade` too.
4. Note the version in the [Dependency Management](dependency-management.md) guide.

`ENV` lines in the Dockerfile do not reach the shells that `kr` opens. Put the tool on the default `PATH` (`/usr/local/bin`, `/usr/bin` or `/home/agent/.local/bin`), and do not rely on an `ENV PATH=...` entry or other variables set there. Docker cannot run inside a session, so do not add tools that need it.

## Giving the Agent Context (Repos, Instructions, README)

For background on why steering files and environment variables matter on AgentCore, see the [Steering Files and Environment Configuration Guide](steering-and-environment-guide.md).

When you send a prompt to the agent, it starts with nothing but a blank workspace and the steering file baked into the image. To make it productive, you need to tell it what to work on. There are three layers to this.

### 1. Include the repo in the prompt

The simplest approach — tell the agent which repo to clone and what to do:

```bash
kr run "Clone https://github.com/<USER>/my-app, read issue #5, fix it, and push a branch"
```

The agent will clone, read the project's own README/docs, and use that to understand the codebase. This works well when the target repo already has good documentation.

### 2. Pre-clone repos onto shared storage (S3 Files)

For repos the agent works on repeatedly, pre-clone them to `/mnt/s3files` so every session starts with the code already present:

```bash
# From inside a session (or with kr sh)
cd /mnt/s3files
git clone https://github.com/<USER>/my-app.git
```

Then your prompts can skip the clone step:

```bash
kr run "In /mnt/s3files/my-app, read issue #5, fix it, push to branch agent/fix-issue-5"
```

Since S3 Files persists across sessions, the repo (and `node_modules`, build caches, etc.) will still be there next time.

### 3. Customize the steering file for your project

The steering file at `kiro/steering/agent.md` is the agent's permanent instruction set. Edit it to include project-specific context the agent should always know.

> **Before you start writing your own steering files:** copy over the example steering docs first, then edit them — don't write `agent.md` from scratch. See [CIC Kiro project steering docs](https://github.com/UBC-CIC/CIC-Kiro-project-structure/tree/main/.kiro/steering) for a working example, or copy your organization's standards into `kiro/steering/`. After copying and editing, rebuild the image with `kr admin build-image` and run `kr upgrade` so the changes take effect.

**Add repo defaults:**

```markdown
## Default Repository

- Repo: https://github.com/<USER>/my-app
- Always `cd /mnt/s3files/my-app` and `git pull` before starting work.
- Default branch: `main`
```

**Add project architecture and conventions:**

```markdown
## Project Context

- This is a Next.js app with a Python FastAPI backend in `backend/`.
- Frontend tests: `npm test` from the root.
- Backend tests: `cd backend && pytest`.
- Always run both test suites before committing.

## Coding Standards

- Use TypeScript strict mode for frontend changes.
- Backend follows PEP 8; format with `black`.
- Never add new dependencies without checking if an existing one covers the use case.
```

**Add README-style instructions the agent should follow:**

```markdown
## How to Work on This Project

1. Pull latest from `main`.
2. Create branch `agent/<description>`.
3. Read the issue carefully — check linked issues and comments.
4. If the issue references a specific file, read that file first.
5. Run the linter (`npm run lint`) before committing.
6. Include the issue number in the commit message.
7. Print a suggested PR title and description (what changed and why). The agent cannot open PRs on the upstream repository.
```

After editing the steering file, rebuild and push the image:

```bash
kr admin build-image
kr upgrade
```

### 4. Use multiple steering files for multi-repo setups

If the agent works across several projects, add more steering files:

```
kiro/steering/
├── agent.md              # Global rules (branch policy, restrictions)
├── my-app.md             # Project-specific context for my-app
└── infrastructure.md     # Rules for infra/CDK changes
```

No Dockerfile change is needed: it already copies the whole `kiro/steering/` directory into the image (`COPY --chown=agent:agent steering/ /home/agent/.kiro/steering/`). Rebuild the image after adding a file. Whether Kiro loads a file on every turn depends on its `inclusion:` front matter, which the image keeps as you wrote it. The only exception is the Dockerfile step that rewrites every `ubc-cic-*.md` file except `ubc-cic-production-safety.md` and `ubc-cic-security-best-practices.md` to `inclusion: manual` (and fails the build if one is not manual). Manual files are not in the agent's context until it reads them: `agent.md` has an "On-demand steering" list that tells it to read `agent-tools.md` and the matching `ubc-cic-*.md` files, and a new file that is not in that list (or in your prompt) is never read. Add a line to that list, or set `inclusion: always` for a short file that applies to every task. Always-on files cost context on every turn.

### 5. Pass context at invocation time (no rebuild needed)

For one-off context that doesn't belong in the image, include it directly in the prompt:

```bash
kr run "
Repository: /mnt/s3files/my-app
Branch from: main

Context: We just migrated from Express to Fastify. The old routes in src/routes/ 
need their handler signatures updated. See MIGRATION.md in the repo root for the 
pattern to follow.

Task: Update all route handlers in src/routes/ to use the Fastify pattern. 
Run tests. Commit and push to branch agent/fastify-migration.
"
```

### Summary

| Method | When to use | Requires rebuild? |
|--------|-------------|-------------------|
| Repo in prompt | Ad-hoc tasks, different repos each time | No |
| Pre-cloned on S3 Files | Frequently used repos, fast start | No |
| Steering file | Permanent project rules and context | Yes |
| Multiple steering files | Multi-project agent | Yes |
| Inline prompt context | One-off instructions, experiment | No |

## Running the office tests

The `kr office` page has three kinds of test, all in `kr/tests`:

- `test_office*.py` and `test_office_static.py` run everywhere. `test_office_static.py` also runs `office.js` in Node (`office_js_harness.js`). Without `node` those tests skip; with `KR_REQUIRE_NODE=1` they fail instead, so set it on a machine or CI job where Node must exist.
- `test_office_browser.py` drives Chromium through `playwright-cli` and runs only with `KR_BROWSER_TESTS=1` (and `playwright-cli` on the PATH). No CI job runs it today. A step for the Ubuntu job that already checks `playwright-cli` and Chrome would run this, from the repository root:

  ```
  cd kr && KR_REQUIRE_NODE=1 KR_BROWSER_TESTS=1 uv run pytest -q -rs -p no:cacheprovider --no-cov tests/test_office_browser.py
  ```

  The first Chromium launch can take up to 240 s. The CI definition is protected from agents, so a person has to add the step.
