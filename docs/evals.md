# ns eval

`ns eval` measures an agent instead of describing it. It starts one background job per fixture task, waits, clones the branch each agent pushed, copies in tests the agent never saw, and prints a table with pass or fail, estimated cost, time and turns for every task. It writes the same data as a results JSON.

It reads the tasks from a checkout of Nightshift (`evals/tasks`), so run it from one, or pass `--dir`. The tasks are listed in [evals/README.md](../evals/README.md), with their limits. No result is published in this repository yet: the harness exists, a run does not.

```bash
ns eval list                                   # the tasks, their dollar caps, the worst-case total
ns eval setup --repo OWNER/ns-eval-fixtures    # once: publish the fixtures to a repository you own
ns eval run --repo OWNER/ns-eval-fixtures --dry-run
ns eval run --repo OWNER/ns-eval-fixtures --tasks t01,t02 --max-usd-total 4 --yes
```

## Commands

| Command | What it does |
|---------|--------------|
| `ns eval list` | Prints each task id, its `max_usd` cap, timeout and tags, and the worst case if every task reaches its cap. Needs no AWS. |
| `ns eval setup --repo OWNER/NAME` | Pushes each task's `repo/` as an orphan branch `eval/<id>` of that GitHub repository, because `ns run` only sees what is on GitHub. Needs only your git credentials. It never forces a push and never touches another branch. A branch that already holds the same files is left alone; a fixture that changed goes to `eval/<id>-v2` (then `-v3`) and the old branch stays. |
| `ns eval run --repo OWNER/NAME` | Starts the jobs, waits, grades, prints the table and writes the results JSON. Refuses to start without `--yes`. |

Flags of `ns eval run` (`--repo`, `--tasks`, `--dir` and `--max-usd-total` also exist as noted below):

| Flag | Meaning |
|------|---------|
| `--repo OWNER/NAME` | The fixtures repository (also `$NS_EVAL_REPO`; there is no default). When it is not yours, jobs push to your fork, and grading clones from the fork. |
| `--tasks t01,t03` | Only these tasks, by full id or its first part. `setup` takes it too. |
| `--engine claude\|kiro`, `--model` | As for `ns run`. Without `--engine`: `$KR_ENGINE`, else the saved engine. |
| `--max-usd-total N` | Refuse when the worst case is above N US dollars (default 10). Claude only. |
| `--yes` | Start the jobs. They spend real money (Claude) or Kiro credits. |
| `--dry-run` | Check the tasks, the fixtures on GitHub and the budget; start nothing. |
| `--parallel N` | Jobs running at once (default 4). The jobs share your current session, as `ns fan` does; start a pool first (`ns pool start N`) and add `--new-session` to give each job its own microVM. |
| `--out FILE` | Where to write the results JSON (default `evals/results/<run-id>.json`; the table goes beside it as `.txt`). |

## Cost control

- Every Claude job gets its task's `max_usd` as `--max-usd`. The default stack cap of 20 US dollars never applies.
- Before anything starts, `ns eval run` adds up the caps (the worst case). It refuses when that is above `--max-usd-total`, and refuses without `--yes`. The caps are estimates from tokens, so the worst case is approximate too.
- With `--engine kiro` there is no dollar cap and no dollar cost: Kiro credits are capped in the Kiro account. The table shows `-` for cost, never 0.
- If you press Ctrl+C or an error stops the run, the jobs still running are cancelled with the same code as `ns cancel`. Sessions and agent branches are left as they are (the run prints `ns stop --all`).

## How a task is graded

1. The job runs on `eval/<id>` with the task prompt. It must exit 0 and push a branch; a task past its `timeout_min` is cancelled and scored `timeout`; one that stops at its cap is scored `budget-exceeded`.
2. `ns eval` clones that branch into a temporary folder (shallow, hooks off, no submodules, `.git` deleted before anything runs).
3. It removes any `hidden/` the agent wrote, copies the task's `hidden/` in, checks that the task's `protect` paths are unchanged, and runs the task's `test` command with a 120 second limit. Pass means exit code 0.

Turns come from `usage.turns` in the job's `result.json`, which `ns status --json` does not show. They are `-` for Kiro.

### What grading does and does not protect

Grading runs code the agent wrote, on your machine. It reduces the risk and is not a sandbox:

- The test command runs with a small environment: `PATH`, a throwaway `HOME`, and a few harmless variables. No AWS, GitHub or other credentials from your shell are passed on.
- The clone has hooks disabled and does not follow submodules; the temporary folder is removed afterwards.
- A hanging test is killed with its whole process group after the limit.
- The code still runs as your user and can read your files and use the network. Run `ns eval` on a machine or account you are willing to run an agent's code on, and read the tasks of a fork before running them: the `test` command comes from `task.yaml`.

## Results JSON (schema_version 1)

`schema_version`, `run_id`, `started_at`, `engine`, `model`, `nightshift_version`, `fixtures_repo`, `runs_per_task` (always 1 for now), `tasks` and `summary`. Each entry of `tasks` has `id`, `job_id`, `passed`, `reason`, `exit_code`, `cost_usd`, `cost_source`, `turns`, `duration_s`, `branch`, `fixture_branch` and `fixture_commit`. Unknown values are `null`, not 0. `summary` has `passed`, `total`, `pass_rate`, `cost_usd` (the sum of the priced tasks, `null` when none is priced), `unpriced`, `median_duration_s` and `median_turns`.

To publish a result, put the JSON and its `.txt` table in `evals/results/published/` (the folder git does not ignore). A test checks that every published JSON is valid and that its table is the one the JSON produces. Do not type a number into a document that is not in a published JSON.

## Not built yet

`--runs N` (repeat each task), `ns eval compare`, a dashboard tab, a scheduled run, and an LLM judge. One run per task is the only mode.
