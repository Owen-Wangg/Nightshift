# ns merge

`ns merge` merges many `agent/*` branches of your fork into one integration branch, tests it and pushes that one branch. No agent is involved: it is one `ns exec` style job that runs a fixed script on the AgentCore VM, so the result is the same every time and it takes seconds, not an LLM's minutes. It replaces merging by hand on a laptop (CRLF and encoding damage, conflicts settled one at a time, a bad commit pushed) and it is also the integrate step of [`ns flow`](flow.md).

```text
ns merge [--base main] [--into agent/integration-NAME | integration/NAME] [--test CMD] [--resolve]
         [--repo OWNER/NAME] [--new-session] BRANCH_OR_GLOB...
```

| Option | Meaning |
| --- | --- |
| `BRANCH_OR_GLOB...` | Branches of your fork. A name with `*`, `?` or `[` is a glob matched against the fork's branch list (`agent/office-*`), case-sensitive, and `*` also matches `/`. A glob that matches nothing and a branch already contained in the base are reported as `skipped`. A named (non-glob) branch that is not on the fork fails the merge with exit 2 (`status: error`), so a typo never ships a partial set. The base, the integration branch, `main`, `master` and `develop` are never merged, even when a glob matches them. At most 30 branches. |
| `--base BRANCH` | Branch the integration branch starts from (default `main`). |
| `--into NAME` | Integration branch. Must be `agent/integration-NAME` or `integration/NAME` (letters, digits, `.`, `_`, `-`). Default: `agent/integration-merge-<UTC date and time>`. It must not exist on the fork yet: ns merge never rewrites a branch. |
| `--test CMD` | Command run (with `bash -c`, in a clean checkout of the merged branch) before anything is pushed. Without it no tests run, the branch is pushed untested and ns says so. The repository's own command is not guessed. The checkout is a fresh git worktree, so install dependencies in the command (`npm ci && npm test`). |
| `--resolve` | If branches are left in conflict, start one `ns run` agent on the integration branch to resolve them (see below). |
| `--repo OWNER/NAME` | The repository (default: the one you are in). Branches are read from and pushed to your fork, or to the repository itself when you own it. |

Like `ns exec`, it must run inside a clone: ns uploads your local changes to the VM as the job's workspace. The merge itself only uses the fork.

## What the job does

1. **Fetch.** Lists the fork's branches, expands the globs, and fetches the base and the branches. The VM's git version is checked for `git merge-tree --write-tree` (git 2.38 or newer). Older git falls back to trial merges in a throwaway worktree, with the same result.
2. **Precheck.** Every pair of branches is merged in memory (`git merge-tree`) and every conflicting pair and file is recorded. Nothing is stopped at the first conflict.
3. **Order.** Branches that conflict with nothing merge first. The order is by the number of pairs a branch conflicts in, then the number of files, then the pairs that only conflict in files the policy can union-merge, then the name. The branch with the most conflicts comes last.
4. **Merge.** Each branch is merged with `git merge --no-ff` into a throwaway worktree. A conflict that the policy below cannot settle aborts that one merge, the branch is recorded as conflicted and the next branch is tried, so the report lists everything that is wrong in one run.
5. **Test.** If every branch merged, `--test` runs.
6. **Push.** Only if all branches merged and the tests passed (or none was given), `HEAD` is pushed to `refs/heads/<into>` without force and checked with `git ls-remote`. Nothing else is pushed, and the script refuses `main`, `master` and `develop` as the target.

The last line of output is machine readable:

```text
NS_MERGE_RESULT {"base":"main","conflict_pairs":[...],"conflicted":[...],"head":"<sha>","into":"agent/integration-x","merged":[...],"order":[...],"pushed":true,"refused":[],"seconds":{"fetch":1.2,"precheck":0.4,"merge":0.9,"test":12.0,"push":1.1,"total":16.0},"skipped":[...],"status":"ok","test_exit":0,"version":1}
```

`status` is `ok`, `conflicts`, `refused`, `tests-failed` or `error` (with an `error` text). With `--test`, the test command runs with `set -o pipefail`; if it moves HEAD, nothing is pushed, the status is `error` and `test_head` holds the new head. `merged`, `conflicted` (`branch`, `files`, `with`, `auto`), `refused` (`branch`, `files`) and `skipped` (`branch`, `reason`) are the per-branch outcomes, `conflict_pairs` has `a`, `b`, `files` and `auto` (the files the policy resolves), `test_exit` is `null` when the tests did not run, `head` is the integration head (`null` if the job failed before merging) and `seconds` holds the time of each step. ns prints a table from it and the compare link.

## Warm test environment

With `--test`, when the checkout has exactly one `uv.lock`, the test command runs in a shared virtualenv kept under `~/.cache/ns-venvs` on the VM (or `NS_VENV_CACHE`), keyed by the lock file and the Python version, so a later merge with the same lock skips `uv sync`. Two merges on the same VM take a file lock so they do not sync one environment at once. A merge waits up to `NS_VENV_LOCK_WAIT` seconds (default 120) for that lock; after that it runs the tests in a private environment that is deleted afterwards. The test command always runs with `set -o pipefail`.

## Conflict policy

Small, fixed, and the same every time:

- **Union merge** for Markdown under `docs/` and for CHANGELOG-like files (`CHANGELOG`, `CHANGES`, `HISTORY`, `NEWS`, `RELEASE_NOTES` with any extension, in any folder): both sides' lines are kept (`git merge-file --union`). It needs both sides to be regular UTF-8 text; a deleted file, a symbolic link or a binary file stays a conflict.
- **Everything else is not guessed.** The branch stays unmerged and is listed with its files and the branches it conflicts with.

## Safety rules

- `core.autocrlf=false` and `core.safecrlf=false` are set for every git command, so line endings are never rewritten. Files kept as the branches wrote them; a file that the union merge writes is UTF-8 without a BOM (a BOM at the start of either side is dropped) and keeps its line endings.
- Before each merge commit, and again over the whole result, ns checks the lines the merge adds for conflict markers (`<<<<<<<` or `>>>>>>>` at the start of a line). A branch that would bring one in is **refused** and not merged. Test files and fixtures (a `test`, `tests`, `spec`, `fixtures` or `testdata` folder, `test_*` files, `*.test.*`, `*.spec.*`, `*_test.*`) are exempt.
- A failing test, a conflict that remains or a refused branch means no push, unless `--resolve` is given (below).
- The job runs git with hooks disabled and in worktrees it removes afterwards. It leaves temporary refs `refs/ns-merge/*` only while it runs.

## Exit codes

`ns merge` exits with the job's exit code. These are new and are not used by any other ns job code:

| Code | Meaning |
| --- | --- |
| 0 | Every branch merged, the tests passed (or none was given) and the branch is pushed. |
| 7 | At least one branch is left in conflict. Without `--resolve` nothing is pushed. |
| 8 | No conflict, but a merge would have committed conflict markers; the branch was refused. |
| 9 | The tests failed on the merged branch. Nothing was pushed. |
| 2 | The job could not run: the base is missing, the integration branch already exists, no branch matched, an unusable name, or git failed. The `error:` line says which. |

Other codes are the usual [ns exit codes](troubleshooting.md#ns-exit-codes) and [job exit codes](troubleshooting.md#job-exit-codes). Ctrl+C stops watching and exits 130; the job keeps running.

## `--resolve`

With `--resolve` the job also pushes the clean part of the integration branch (merged branches only, untested) when conflicts or refused branches remain. ns then starts **one** `ns run` agent on that branch. Its prompt holds the conflict report, the conflicting pairs and files, the summary of the job that wrote each conflicting branch (found through the `result.json` of your last 50 jobs; missing when ns cannot find it), the test command, and the instruction to merge the remaining branches, resolve, run the tests and push the same branch with `git push origin <into>`. The guard still applies to that agent. `ns merge` exits with the agent's exit code. Without `--resolve`, ns prints the report and exits 7 or 8.

## Limits

- The job log starts with the whole command (the compressed script, about 10 KB), as for any `ns exec` job.
- The script is run with the VM's `python3` and `git`. It checks pairs of branches, not the final order of every possible merge, so a conflict between a branch and the base that moved on is found when that branch is merged (it is then listed with an empty `with`).
- The tests run in a new worktree without `node_modules` or other untracked caches.

## `ns ship`

```bash
ns ship 'agent/office-*' --into integration/office (--test "cd ns && uv run pytest -q" | --no-test) [--title T] [--upstream OWNER/NAME] [--dry-run]
```

`--test CMD` is required unless you pass `--no-test` (the two exclude each other). `--no-test` prints a warning and writes it into the PR body; With `--test`, `ns ship` refuses to open or merge the PR unless the tests ran and exited 0. It needs `gh` installed and logged in on your laptop.

One command for the whole path from branches to a merged upstream `main`. `--into` is required (`agent/integration-NAME` or `integration/NAME`); `--base` is always `main`. It reuses the `ns merge` code, then works on your local clone with `gh` and `git`:

1. Detects the fork and the upstream: `gh repo view <slug of the origin remote>` gives the fork and its parent (override the parent with `--upstream OWNER/NAME`), and the clone's git remotes give the remote names. It stops if no remote points at either repository.
2. Refuses if the worktree is dirty, or if local `main` has commits that the fork's `main` or the upstream's `main` lacks (unpushed or diverged). If the fork's `main` is behind the upstream's, it is fast-forwarded first with a plain push of `<upstream>/main` (no force); if it has commits the upstream lacks, `ns ship` stops. So the tested tree is the one that lands.
3. Runs `ns merge` (with `--test`, if given). Anything other than exit 0 ends `ns ship` with that exit code and nothing else happens.
4. Opens a PR from the fork's integration branch to the upstream's `main` (`gh pr create`; the title defaults to `Merge <into>`) and squash-merges it with `gh pr merge --squash --match-head-commit <tested head> --subject <PR title> --body <summary>`, so `main` gets one commit per ship and no merge commit, and a push to the branch after the test cannot land untested. An open PR for the same head is reused instead of creating another. Before that, ns ship refuses if the upstream's default branch is not `main`, and refuses if an open PR for the same head targets another base (it names the PR). After creating or reusing the PR it checks with `gh pr view` that the base is `main` and that the PR head is the tested head, and refuses otherwise. If the merge fails, ns prints `PR open: <url>`; fix the cause and run `ns ship` again. The squash commit's subject is the PR title. Its body is `PR #<number>`, then one bullet per unique non-merge commit subject of the merged branches (at most 25, then `- and N more`). It never holds a `Co-Authored-By` line or any AI credit.
5. Fast-forwards local `main` from the upstream remote (`git merge --ff-only`, or `git fetch <upstream> main:main` when another branch is checked out), then runs `git push <fork> main:main`. Neither can rewrite history; nothing is forced.
6. For each branch that `ns merge` reported as merged (not the others that only match the globs) and the integration branch, runs `git merge-base --is-ancestor` against the tested integration head that was squash-merged (after a squash the branches are no longer ancestors of `main`) and deletes the branch on the fork only if it is in that head. Only `agent/*` branches and the integration branch are ever deleted, never the fork's default branch or any other name. The others are kept and listed. Pushing `main` and deleting those branches is one `git push --atomic`: if the fork refuses `main` (protected branch, hook, non fast-forward), no branch is deleted either and `ns ship` fails with the git error. If the push fails only because a branch is already gone from the fork, `ns ship` asks the fork which names are left and retries once without the gone ones, so `main` is not held back. Pushes run with `LC_ALL=C` so this check does not depend on git's language. Ctrl+C during `ns ship` is answered within a fraction of a second.
7. Prints a summary: the PR URL, `Tests: passed` only when a `--test` command ran, exited 0 and ran and the tree of the tested head equals the tree of the squash commit that landed on `main` (compared with `git rev-parse SHA^{tree}`; otherwise `not run` or `not verified on the merged sha`), the `tested sha` and the squash sha, what happened to `main`, the deleted and kept branches.

`--dry-run` does only step 1 (the read-only detection) and prints all the steps; it merges, pushes and deletes nothing. `--new-session` is passed on to `ns merge`. If step 5 or 6 fails after the PR merged, ns says the PR is merged and prints the git commands to finish by hand.
