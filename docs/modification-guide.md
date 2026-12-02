# Modification Guide

How to change what the agent does and knows. The steering files are copied into the image, so changes need a rebuild: `kr admin build-image` then `kr upgrade` (or the legacy rebuild in the [Deployment Guide](deployment-guide.md#updating-the-image)).

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Works fork-based: fetches from the upstream repo, pushes branches to your fork, and prints a compare link so you can open the PR yourself. It never merges.

`agent.md` uses the placeholders `<FORK_OWNER>` and `<UPSTREAM_OWNER>`. Fill them in, plus your default repository and its build and test commands, in `kiro/steering/project.md`:

```bash
cp kiro/steering/project.example.md kiro/steering/project.md
# edit project.md, then rebuild the image and run deploy.py
```

`project.md` is git-ignored so your personal settings stay out of the repo, but every file in `kiro/steering/` is copied into the image. The same applies to organization standards you copy in (for example `ubc-cic-*.md`).

## Giving the Agent Context (Repos, Instructions, README)

When you send a prompt to the agent, it starts with nothing but a blank workspace and the steering file baked into the image. To make it productive, you need to tell it what to work on. There are three layers to this.

### 1. Include the repo in the prompt

The simplest approach — tell the agent which repo to clone and what to do:

```powershell
python connect_win.py --prompt "Clone https://github.com/<USER>/my-app, read issue #5, fix it, and open a PR"
```

The agent will clone, read the project's own README/docs, and use that to understand the codebase. This works well when the target repo already has good documentation.

### 2. Pre-clone repos onto shared storage (S3 Files)

For repos the agent works on repeatedly, pre-clone them to `/mnt/s3files` so every session starts with the code already present:

```bash
# From inside a session (or via --cmd)
cd /mnt/s3files
git clone https://github.com/<USER>/my-app.git
```

Then your prompts can skip the clone step:

```powershell
python connect_win.py --prompt "In /mnt/s3files/my-app, read issue #5, fix it, push to branch agent/fix-issue-5"
```

Since S3 Files persists across sessions, the repo (and `node_modules`, build caches, etc.) will still be there next time.

### 3. Customize the steering file for your project

The steering file at `kiro/steering/agent.md` is the agent's permanent instruction set. Edit it to include project-specific context the agent should always know.

> **Before you start writing your own steering files:** copy over the example steering docs first, then edit them — don't write `agent.md` from scratch. See [CIC Kiro project steering docs](https://github.com/UBC-CIC/CIC-Kiro-project-structure/tree/main/.kiro/steering) for a working example, or use the copy commands in [First-Time Setup](deployment-guide.md#first-time-setup) above. After copying and editing, remember to rebuild and push the image (step 4 in [Updating the Image](deployment-guide.md#updating-the-image)) so the changes take effect.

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
7. Open a PR with a summary of what was changed and why.
```

After editing the steering file, rebuild and push the image:

```powershell
docker buildx build --platform linux/arm64 -t "<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/coding-agents-kiro:latest" -f kiro/Dockerfile kiro --push
python deploy.py
```

### 4. Use multiple steering files for multi-repo setups

If the agent works across several projects, add more steering files:

```
kiro/steering/
├── agent.md              # Global rules (branch policy, restrictions)
├── my-app.md             # Project-specific context for my-app
└── infrastructure.md     # Rules for infra/CDK changes
```

Update the Dockerfile to copy them all:

```dockerfile
COPY --chown=agent:agent steering/ /home/agent/.kiro/steering/
```

Kiro reads all `.md` files in the steering directory, so each file adds to the agent's knowledge without replacing the others.

### 5. Pass context at invocation time (no rebuild needed)

For one-off context that doesn't belong in the image, include it directly in the prompt:

```powershell
python connect_win.py --prompt @"
Repository: /mnt/s3files/my-app
Branch from: main

Context: We just migrated from Express to Fastify. The old routes in src/routes/ 
need their handler signatures updated. See MIGRATION.md in the repo root for the 
pattern to follow.

Task: Update all route handlers in src/routes/ to use the Fastify pattern. 
Run tests. Commit and push to branch agent/fastify-migration.
"@
```

### Summary

| Method | When to use | Requires rebuild? |
|--------|-------------|-------------------|
| Repo in prompt | Ad-hoc tasks, different repos each time | No |
| Pre-cloned on S3 Files | Frequently used repos, fast start | No |
| Steering file | Permanent project rules and context | Yes |
| Multiple steering files | Multi-project agent | Yes |
| Inline prompt context | One-off instructions, experiment | No |
