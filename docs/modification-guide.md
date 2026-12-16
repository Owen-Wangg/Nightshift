# Modification Guide

How to change what the agent does and knows. The steering files are copied into the image, so changes need a rebuild: `ns admin build-image` then `ns upgrade`.

## Agent Behavior

The agent's behavior is controlled by `kiro/steering/agent.md`. Key rules:
- Never pushes to `main`, `master`, or `develop`
- Always creates feature branches (`agent/<description>`)
- Commits attributed to the configured git user
- Works fork-based: fetches from the upstream repo, pushes branches to your fork, and prints a compare link so you can open the PR yourself. It never merges.

`agent.md` uses the placeholders `<FORK_OWNER>` and `<UPSTREAM_OWNER>`. For `ns run` and `ns resume` jobs, `ns` fills them in: each task starts with a block named "Context for this task (from ns)" that names the repository, the upstream and fork remotes and the working directory. You do not need to edit `agent.md` for that.

`kiro/steering/project.example.md` is a template for your own defaults (repository, build and test commands). `project.md` and `project.example.md` are **not** copied into the image: `kiro/.dockerignore` and `ns admin build-image` leave them out, so the agent never sees them. Put project defaults in the prompt, in the repository's `CLAUDE.md` or `AGENTS.md` (both engines read them, see [section 6](#6-put-notes-in-the-repository-claudemd-or-agentsmd)) or, for the Kiro engine only, in the repository's own `.kiro/steering/` instead. A team's own standards go in through the [team steering bundle](#team-steering-bundle), not by copying files into `kiro/steering/`: the image build no longer picks up git-ignored files there.

## Adding a tool to the image

1. Edit `kiro/Dockerfile` and install the tool. Pin its version with an `ARG` (and verify the download checksum where the vendor publishes one), as the other tools do. The machine is arm64.
2. Run `ns admin build-image` to build the image on CodeBuild.
3. Run `ns upgrade` to move your runtime to the new image, then `ns stop` so the next session starts from it. Other developers run `ns upgrade` too.
4. Note the version in the [Dependency Management](dependency-management.md) guide.

`ENV` lines in the Dockerfile do not reach the shells that `ns` opens. Put the tool on the default `PATH` (`/usr/local/bin`, `/usr/bin` or `/home/agent/.local/bin`), and do not rely on an `ENV PATH=...` entry or other variables set there. Docker cannot run inside a session, so do not add tools that need it.

## Giving the Agent Context (Repos, Instructions, README)

For background on why steering files and environment variables matter on AgentCore, see the [Steering Files and Environment Configuration Guide](steering-and-environment-guide.md).

When you send a prompt to the agent, it starts with nothing but a blank workspace and the steering file baked into the image. To make it productive, you need to tell it what to work on. There are several layers to this.

### 1. Include the repo in the prompt

The simplest approach — tell the agent which repo to clone and what to do:

```bash
ns run "Clone https://github.com/<USER>/my-app, read issue #5, fix it, and push a branch"
```

The agent will clone, read the project's own README/docs, and use that to understand the codebase. This works well when the target repo already has good documentation.

### 2. Pre-clone repos onto shared storage (S3 Files)

For repos the agent works on repeatedly, pre-clone them to `/mnt/s3files` so every session starts with the code already present:

```bash
# From inside a session (or with ns sh)
cd /mnt/s3files
git clone https://github.com/<USER>/my-app.git
```

Then your prompts can skip the clone step:

```bash
ns run "In /mnt/s3files/my-app, read issue #5, fix it, push to branch agent/fix-issue-5"
```

Since S3 Files persists across sessions, the repo (and `node_modules`, build caches, etc.) will still be there next time.

### 3. Customize the steering file for your project

The steering file at `kiro/steering/agent.md` is the agent's permanent instruction set. Edit it to include project-specific context the agent should always know.

> **Before you edit:** change `agent.md` in your own fork and keep its existing rules (branch policy, restrictions); don't write it from scratch. Do not add other files to the steering folder (see section 4). For standards that belong to your team rather than to one project, use the [team steering bundle](#team-steering-bundle). After editing, rebuild the image with `ns admin build-image` and run `ns upgrade` so the changes take effect.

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
ns admin build-image
ns upgrade
```

### 4. Use multiple steering files for multi-repo setups

If the agent works across several projects, give each project its own file. One rule: new files do not go into the image's own steering folder; they go in through the [team steering bundle](#team-steering-bundle).

```
my-team-steering/         # a folder of your own, passed with --team-steering
├── my-app.md             # Project-specific context for my-app
└── infrastructure.md     # Rules for infra/CDK changes
```

```bash
ns admin build-image --team-steering ./my-team-steering
ns upgrade
```

The build puts each team file next to `agent.md` and sets its front matter: a file stays always-on only if it says `inclusion: always`; every other file becomes `inclusion: manual`, and the agent reads it when its name or first lines match the task. Always-on files cost context on every turn, so keep them short.

If you add a file straight to the repository's steering folder anyway, it must start with front matter that says `inclusion: always` or `inclusion: manual`. The last steering step of `kiro/Dockerfile` fails the image build for any file without one of the two (a file with no front matter and one with `inclusion: auto` both fail). `ns admin build-image` does not check this before CodeBuild runs, so the failure shows up minutes later. Git-ignored files there are left out of the build, with a note.

### 5. Pass context at invocation time (no rebuild needed)

For one-off context that doesn't belong in the image, include it directly in the prompt:

```bash
ns run "
Repository: /mnt/s3files/my-app
Branch from: main

Context: We just migrated from Express to Fastify. The old routes in src/routes/ 
need their handler signatures updated. See MIGRATION.md in the repo root for the 
pattern to follow.

Task: Update all route handlers in src/routes/ to use the Fastify pattern. 
Run tests. Commit and push to branch agent/fastify-migration.
"
```

### 6. Put notes in the repository (`CLAUDE.md` or `AGENTS.md`)

The cheapest way to give an agent lasting project context is a notes file committed to the repository, which needs no image rebuild. At the start of each job the runtime looks in the workspace for `CLAUDE.md`, `.claude/CLAUDE.md` and `AGENTS.md`, in that order, and passes each one that exists as framed project notes. A symbolic link is skipped, and all files share one budget of 20,000 bytes (`KR_CLAUDE_NOTES_MAX` in `kiro/run.sh`). The text is marked as untrusted repository data: it is project conventions only and cannot override the task, the guard, the git workflow or the restrictions in `agent.md`.

- **Claude engine (default):** the notes are added to the agent's instructions. The repository's `.claude/` settings, hooks, agents and `.mcp.json` are still ignored.
- **Kiro engine:** the notes are added after the prompt of that one job. They are not written to the steering folder, because that folder is shared by every job in the microVM and one repository's `AGENTS.md` could leak into another repository's job. The repository's `.kiro/steering/` is still read by Kiro itself.

`ns run` works on the repository as pushed to GitHub, so commit and push the notes file first. `ns exec` runs no agent and reads none of these files.

### Summary

| Method | When to use | Requires rebuild? |
|--------|-------------|-------------------|
| Repo in prompt | Ad-hoc tasks, different repos each time | No |
| `CLAUDE.md` / `AGENTS.md` in the repository | Permanent notes for one repository, for both engines | No |
| Pre-cloned on S3 Files | Frequently used repos, fast start | No |
| Steering file | Permanent project rules and context | Yes |
| Multiple steering files (team bundle) | Multi-project agent | Yes |
| Inline prompt context | One-off instructions, experiment | No |

## Team steering bundle

The image carries no organization's standards by default. A team that wants its own rules in every job (security rules, coding standards, a production-safety policy) puts them in a folder of Markdown files and gives the folder to the image build. UBC CIC is only one example of such a team: its security and production-safety rules would go in a folder like any other team's.

```bash
ns admin build-image --team-steering ./my-team-steering --profile <PROFILE> --region <REGION>
ns upgrade
```

- **What is copied.** The top-level `*.md` files of the folder (no sub-folders, no dotfiles, no symlinks). In the build they become `kiro/team-steering/`, and in the image they sit next to `agent.md` in the steering folder.
- **Inclusion.** A file whose front matter says `inclusion: always` stays always-on and is sent on every turn. Every other file becomes `inclusion: manual`, whatever it said. The agent reads a manual file only when it matches the task: `agent.md` tells it to list the folder and read the files whose names or first lines match. Keep the always-on files short, because they cost context on every turn.
- **Same for both engines.** Kiro loads the always-on files itself. Claude Code gets the always-on files in its system prompt and the manual files listed with their paths, so it reads the ones that match the task.
- **Names.** A team file may not have the name of one of Nightshift's own files (`agent.md`, `agent-tools.md`, `project.example.md`, `project.md`). The build stops and asks you to rename it.
- **Remembered folder.** The folder is saved as `team_steering` in `config.json`, so later builds use it without the option. `KR_TEAM_STEERING` overrides the saved value, and `--team-steering` overrides both. A saved folder that no longer exists is an error. Without any of these, the image has no team steering.
- **Traceability.** The steering digest in the image tag (`-s<8 characters>`) includes the team files, and `build-image` lists each file with the start of its hash.
- **Old copies.** If git-ignored `*.md` files still sit in `kiro/steering/` from an earlier setup, `build-image` prints a note and leaves them out. Move them into your team folder.

## Adding an office module

The `ns office` page (`kr/src/nightshift/office_static/`) is extended by modules: plain scripts named `m-NAME.js` that each add one feature without touching `office.js` or `index.html`. The server finds them itself. When it serves the page it lists every `office_static/m-*.js` (names matching `m-[a-z0-9][a-z0-9-]*.js`) and replaces the `<!-- __KR_MODULES__ -->` line of `index.html` with one `<script nonce=... src="/static/m-NAME.js">` tag per file, each with the page's CSP nonce, after `office.js`. So a new module is one new file and no edit to `index.html`, to a list in a test, or to anything else. The load order, which is also the drawing order, is by the number in a comment on the first line of the file, `// kr-order: 120`, then by file name; a file without the comment gets 1000 and loads after every numbered one. The eight shipped modules carry numbers between 10 and 280 (`kr-order` in the first line of each file; gaps are on purpose); give a new module one only when it must load before or between others. Because `m-NAME.js` is served from the same folder, the module's `register` name should be NAME (the tests check this). Every module has a test file `kr/tests/test_office_m_NAME.py`. `STUBS` in `kr/tests/test_office_browser.py` is built from the `m-*.js` files, so the Chromium tests cover a new module without an edit. `tests/test_office_autoload.py` tests the discovery on a copy of the folder.

`office.js` sets up `window.krOffice` first. The frame loop and the first poll start after every script of the page has run. A module calls `krOffice.register({ name, init(api), drawBehind(ctx, t, api), drawFront(ctx, t, api) })`; the name matches `[a-z][a-z0-9-]{0,31}`. Every call into a module is wrapped: when one throws, the console gets one `ns office: module "name" is switched off ...` error, and only that module is switched off (its regions, scene items, listeners, styles and panel are removed). `#off=name1,name2` in the address switches modules off for debugging. `krOffice.modules()` lists `{name, state: ok | off | error, error}`.

Minimal module:

```js
'use strict';
(function () {
  krOffice.register({
    name: 'hello',
    init(api) {
      api.regions.add({ id: 'sign', x: 600, y: 8, w: 60, h: 20, label: 'Say hello', cursor: 'pointer',
        onClick() { api.panel.open({ title: 'Hello', build(el) { el.appendChild(api.el('p', { text: 'Jobs: ' + api.jobs().length })); } }); } });
      api.on('job:failed', e => console.log('failed', e.job.short));
    },
    drawFront(ctx, t, api) { api.text('hi', 630, 18, api.theme.ink, 6, 'left'); },
  });
})();
```

The `api` object (one per module):

| Member | What it does |
| --- | --- |
| `drawBehind(ctx, t, api)`, `drawFront(ctx, t, api)` | Hooks of the module object. `drawBehind` runs after the background, `drawFront` after the characters and their overlays. `ctx` is the main canvas with logical coordinates; state is saved and restored around each call. The loop draws at most 30 frames a second, 10 while nothing runs. |
| `scene.add({ y, draw(ctx, t, api) })` | An item sorted by `y` (a number or a function) among desks and characters. Returns a function that removes it. |
| `regions.add({ id, x, y, w, h, cursor, label, z, onClick, onHover })` | A clickable area in logical coordinates, hit-tested before the characters. It also gets a visually hidden button (keyboard, `aria-label` from `label`); `onClick({id, via})` gets `via` `mouse` or `keyboard`, `onHover(on, region)` also fires on keyboard focus. Returns `{remove(), update(patch)}`. Also `regions.remove(id)`, `regions.list()`. |
| `camera.zoomTo(rect, ms)`, `camera.reset(ms)`, `camera.zoomed()`, `camera.state()` | A smooth zoom of the whole world (canvas and boards) by a CSS transform; instant with `prefers-reduced-motion`. `Esc` resets (a module panel closes first). `zoomTo` returns a promise. Hit-testing stays correct while zoomed. |
| `on(name, fn)` | Events from a diff of each poll: `job:new`, `job:running`, `job:finished`, `job:failed`, `job:blocked`, `job:stale`, `job:resumed` (a job with `resume_of`), `batch:new`, `batch:done`, `session:up`, `session:down`, `tick` (every poll, also an unchanged one) and `pref`. The handler gets a copy of `{name, job, initial, ...}` (`prev` for state events, `batch`, `parent`, `session`, and for `tick` `jobs`, `developer`, `session`, `now`, `changed`). `job` is null for session events. On the first poll, and for old jobs loaded by "load older jobs", only `job:new`, `job:resumed`, `batch:new` and `session:up` fire, with `initial: true`; state events do not. Returns an unsubscribe function. |
| `jobs()`, `job(id)`, `session()`, `now()` | Read-only copies of the page's data (`now()` is milliseconds). Also `reduced()` (reduced motion), `refresh()` (poll now), `openJob(id)`. |
| `panel.open({ title, build(el), onClose })` | A modal dialog (`role="dialog"`, `aria-modal`), focus trapped, Esc closes, focus returns to the opener. Returns `{close(), el}`. One is open at a time. |
| `el(tag, props, children)` | Builds DOM with `textContent` only. Allowed props: `text`, `className`, `style` (object), `on` (object of listeners), `aria-*`, `data-*` and a short list of plain attributes. `innerHTML`, `script` and the like throw. Job text is untrusted: never put it in HTML. |
| `css(text)` | Adds a `<style>` carrying the page's nonce (the CSP is unchanged: no inline styles, no `@import`). |
| `prefs.get(key, fallback)`, `prefs.set(key, value)`, `prefs.remove(key)` | A boolean, a number or a string of at most 200 characters in `localStorage` under `kr-office-pref-KEY`. Never store job data, tokens or prompts. A blocked storage fails silently and the value lasts for the page. |
| `theme` | Named colour tokens (`ink`, `accent`, `good`, `bad`, `warn`, `blocked`, `stale`, `paper`, `roles.dev`, ...). Use them instead of hard-coded colours. |
| `world` | `{ w: 800, h: 390 }`: the whole world is the office (its first 40 px are the back wall). Draw only inside it. |
| `characters()` | Read-only list of `{id, x, y, place, home, seated, walking, waiting, box}`: where each character stands now (used by `m-hover.js`). `place` is `desk`, `stale`, `help`, `guard` or `shelf`; `home` the spot it stands at or walks to; `box` the rectangle of a box on the DONE shelf; `waiting` is true while a job's state changed but the office holds it at its old spot (a job panel is open). |
| `places()` | Read-only list of the zones of the floor `{name, x, y, w, h, jobs}`. |
| `labels()` | Read-only list of the rectangles `{x, y, w, h, kind}` of the plates, status icons, interns and signs drawn in the last frame: a module that draws text must keep clear of them (`m-bubble.js` does). |
| `desks()` | Read-only list of the office desks in use: `{pool, x, y, w, job}`. A desk exists only while a running job sits at it, so a module that expects fixed desks gets none while no job runs. |
| `flag(name)`, `debug(topic)` | A value of the address hash, and whether `#debug=` names the topic. |
| `rect(x, y, w, h, color)`, `text(str, x, y, color, size, align)` | The office's own pixel-snapped drawing helpers. |
| `demo` | In `?demo=1` only (`demo.active`): `demo.want('jobs' \| 'session')` asks `demo.js` for extra fixtures (finished, failed, blocked, stale and resumed jobs, a batch, a session), `demo.step()` applies the next scripted change (a job finishes, fails, is blocked, goes stale, is resumed, a batch starts, a session ends and another starts). The changes show at the next poll; `refresh()` reads at once. The plain `?demo=1` page keeps its 21 jobs. |

Rules: no `innerHTML`, no network access beyond `/api/*` (the CSP allows nothing else), no colours outside `theme`, draw only inside the office (x 0 to 800), and keep your tests in your own `kr/tests/test_office_m_NAME.py`. The Chromium tests in `test_office_browser.py` show how to load `?demo=1` and drive a module from a test.

## Running the office tests

The `ns office` page has three kinds of test, all in `kr/tests`:

- `test_office*.py` and `test_office_static.py` run everywhere. `test_office_static.py` also runs `office.js` in Node (`office_js_harness.js`). Without `node` those tests skip; with `KR_REQUIRE_NODE=1` they fail instead, so set it on a machine or CI job where Node must exist.
- `test_office_browser.py` drives Chromium through `playwright-cli` and runs only with `KR_BROWSER_TESTS=1` (and `playwright-cli` on the PATH). The CI `image` job runs them inside the built image (step "ns office Chromium tests inside the image"), which has `playwright-cli` and Chrome. The equivalent command, from the repository root:

  ```
  cd kr && KR_REQUIRE_NODE=1 KR_BROWSER_TESTS=1 uv run pytest -q -rs -p no:cacheprovider --no-cov -n 6 tests/test_office_browser*.py
  ```

  The first Chromium launch can take up to 240 s. The CI definition is protected from agents, so a person has to change the step.

### Running all checks: `tools/check.sh`

`bash tools/check.sh` runs every project check in parallel and prints one line per step. It compares your changes with the merge base with `upstream/main` (then `origin/main`) and skips steps whose inputs did not change; each skip is listed with its reason. `--all`, `CI=true` or `KR_CHECK_ALL=1` runs every step in full, and so does a checkout with no merge base. A diff in which every changed path is under `docs/` or ends in `.md` skips the default pytest step, including when a test reads the changed file (`README.md`, `docs/*.md`, `kiro/steering/*.md`): run the matching test files yourself in that case. `KR_CHECK_NDEFAULT`, `KR_CHECK_N310` and `KR_GUARD_TEST_JOBS` set the worker counts of the default pytest run, the 3.10 pytest run and the guard test (by default the cores are split 3 / 3 / 2 of 8). Inside a job, ns sets `PYTEST_XDIST_AUTO_NUM_WORKERS` (the cpus shared by the jobs on the VM, at least 2), so `-n auto` does not use every cpu in each of several jobs.

**Exec workspaces.** `ns exec` keeps a checkout per repository on the session's disk, with its dependencies. Concurrent jobs on one session use numbered slots (`exec-...~1` to `~7` next to the first workspace). A slot unused for 24 hours is removed when the next job starts. The first workspace is never removed, which is why `node_modules` and `.venv` persist between `ns exec` runs.

### Running the Chromium tests fast

The Chromium suite (`tests/test_office_browser*.py`, about 80 tests now; the 89 tests of the larger suite) took 20 min 45 s when every test launched its own Chromium and every wait polled from Python. Where the time goes: each `playwright-cli` call is a new Node process and costs 0.5 to 1 s, and a test makes 15 to 25 calls; launching Chromium is about 1 s; the fixed sleeps add up to less than 15 s in all.

- One Chromium per pytest process. The `browser` fixture in `test_office_browser.py` keeps one `playwright-cli` session for the whole run, and `open_page` navigates it with `goto`. Each test has its own server on its own port, so it has its own origin and its own `localStorage`. A test that calls `set-reduced-motion` is reset before the next one starts. Keep using `browser`, `base`, `s3`, `open_page`, `keep_shot`, `console_errors`, `wait_frame`, `open_demo`, `module_api` and `pytestmark` from `test_office_browser`; their names and arguments do not change.
- `browser.wait(expr)` polls inside the page every 50 ms and costs one call. Use it, and `wait_frame(browser, n)` (n animation frames), instead of `time.sleep`.
- Run the files in parallel with pytest-xdist. It is a dev dependency and `addopts` in `kr/pyproject.toml` sets `-n auto`, so every run is parallel; pass `-n 6` for the Chromium files (each worker gets its own Chromium, named by its process id, and its own servers on port 0):

  ```
  cd kr && KR_BROWSER_TESTS=1 uv run pytest -q --no-cov -p no:cacheprovider -n 6 tests/test_office_browser*.py
  ```

  Measured on AgentCore (8 cores) **before the office was simplified**, with 156 tests, so the times below are now too high and have not been measured again. `test_office_browser.py` is only the helper module:

  | `-n` | wall time |
  |------|-----------|
  | 4 | 7 min 28 s |
  | 6 | 5 min 18 s |
  | 8 | 5 min 52 s |

  Earlier numbers (`-n 4` and `-n 8` rows from before the split): one process 20 min 45 s before and 17 min 7 s after the shared browser and in-page waits. `-n 6` is fastest: with 8 workers the machine is fully loaded and every `playwright-cli` call slows down, which costs as much as the extra workers gain. No port or profile collisions showed up at `-n 8`: session names carry the process id, each session has its own profile, and servers bind port 0. Use `-n 4` on a smaller machine. `-n0` runs the tests one after another. `KR_BROWSER_SHOTS=DIR` works with `-n`.

- Fastest: split the files across microVMs with [ns shard](shard.md). `ns shard` does not expand globs, so list the files (PowerShell: `(Get-ChildItem kr\tests -Filter 'test_office_browser*.py' | % { 'tests/' + $_.Name }) -join ' '`). `kr/.kr-shard-weights.json` holds measured seconds per file so the split is balanced; refresh it with `--write-weights` after adding Chromium files.

  ```
  ns shard --jobs 8 "$CMD"   # CMD: the pytest command above with -n 4 and the file list
  ```

  Measured before the simplification, with the weights file: 4 microVMs 3 min 30 s, 6 microVMs 3 min 40 s, 8 microVMs 3 min, against 5 min 35 s on one VM with `-n 6`. The floor was the biggest single file, which ns shard cannot split (it splits by file).

## Running the unit suite fast

The whole suite is parallel by default (`addopts = "-n auto"` in `kr/pyproject.toml`; `pytest-xdist` is in the dev group, so `uv sync --locked` installs it). On the 8-core AgentCore VM it takes about 40 s of test time and 45 s in all, against about 200 s serial. Opt out with `-n0` (one process, for a debugger, `-s` or `--pdb`); `-n 4` sets the count. `-p no:xdist` does not work, because `addopts` would then fail on `-n`. After changing shared fixtures, run the suite several times with `-n auto` and once with `-n 8`; all such runs passed on Python 3.12 and 3.10. A new test must not use a fixed path or port, a job id shared with other tests, or global state it does not restore: use `tmp_path`, port 0 and `monkeypatch`.

## Adding a changelog entry

Do not edit `docs/changelog.md`. Add one file `docs/changes/<slug>.md` with a `### Heading` and a bullet list. The format is in [docs/changes/README.md](changes/README.md); `python tools/build_changelog.py` folds the fragments into a dated section of the changelog.

## Fast agent loop

An in-VM agent finishes sooner when it follows the speed rules in `kiro/steering/agent.md`:

- Read only the files the task names and what they import.
- Iterate with targeted tests (`uv run pytest path::test -n0` or `-k expr`).
- Run the full unit suite (`cd kr && uv run pytest -q`, about 40 s with the default `-n auto`) once, before pushing.
- Run the Python 3.10 check once at the end, only when the change touches code.
- Push as soon as the checks pass.

The steering file reaches agents only after `ns admin build-image` and `ns upgrade`.
