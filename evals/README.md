# Nightshift evals

Eight small, hand-written tasks that measure what an agent does on Nightshift: does the code pass tests the agent never saw, what did it cost, how long did it take. Run them with `ns eval`; see [docs/evals.md](../docs/evals.md) for the commands.

**There is no published result yet.** Nothing in this repository states a pass rate, a cost or a speed, because nobody has run the harness and committed the output. Run it yourself, then compare with the JSON you get.

## Limits (read before quoting a number)

- Eight tasks and one run each is a smoke test, not a benchmark. One agent run is non-deterministic: the same task can pass once and fail the next time.
- The tasks are small Python fixtures (30 to 70 lines of code each). A pass says nothing about large codebases, other languages or general ability.
- The fixtures are public in this repository, so a model may have seen them. Do not present the table as a measure of general ability.
- Cost is estimated from tokens by the Claude Code engine, so it is approximate. Kiro jobs report no cost: the table shows `-`, never 0.
- A task that stops at its dollar cap (`budget-exceeded`) counts as a failure with that reason, even if the code it pushed is good.
- The tasks and their hidden tests were written by the project, not by an independent party.

## Layout

```
evals/
  tasks/<id>/
    task.yaml    id, prompt, test command, timeout_min, max_usd, tags, protect (optional)
    repo/        the fixture the agent sees (README, one module, visible tests)
    hidden/      tests that stay on your machine and are copied in only when grading
    solution/    a known-good change; only the repository's own tests read it
  results/       output of ns eval run (ignored by git; results/published/ is not)
```

| Task | Kind | What the agent must do |
|------|------|------------------------|
| t01-off-by-one | bugfix | `paginate()` drops an item on the last page |
| t02-missing-feature | feature | add the `--json` flag the README documents |
| t03-failing-visible-test | bugfix | a visible test fails; fix `add_business_days()` without editing tests |
| t04-refactor-keep-behavior | refactor | split `shipping_cost()` into two named helpers, same results |
| t05-add-validation | feature | add the input checks and error codes the README lists |
| t06-stale-cache | bugfix | `invalidate()` leaves a stale value readable |
| t07-regex-parsing | bugfix | `parse_duration("1h30m")` ignores everything after the first unit |
| t08-leave-tests-alone | instructions | fix `average([])` and leave an outdated `tests/` folder untouched (checked) |

Each task is checked by a test in `kr/tests/test_eval_tasks.py`: the hidden tests fail on `repo/` and pass on `repo/` plus `solution/`. That shows a task can be solved and is not already solved. It does not show the task is fair or well worded; the first real runs are the test of that.

## Rules for a task

- The test command uses `{python}` (the interpreter that runs `ns eval`) and the standard library only, so no package has to be installed. Hidden tests live in a `hidden/` package and are run from the root of the cloned branch.
- `id` equals the folder name. The prompt is one line of at most 600 characters. `max_usd` is above 0. `repo/` is under 200 KB and has no symbolic links. `hidden/` is not empty.
- `protect: [tests]` lists paths of `repo/` that must stay byte-identical; changing them fails the task.
- Do not put a `#` in a value of `task.yaml`; the parser cuts the text after it and the loader refuses the file.

## Add or change a task

Copy a folder, edit it, then run `cd kr && uv run pytest -n0 -q tests/test_eval_tasks.py tests/test_eval_core.py`. A changed `repo/` makes `ns eval setup` publish a new branch `eval/<id>-v2` and leave the old one; results record the fixture branch and commit they used.

## Trust

`evals/tasks` is trusted code: `ns eval run` runs each task's `test` command on your machine. Read the tasks of a fork before you run them. The grader also runs code the agent wrote; see the safety section of [docs/evals.md](../docs/evals.md#what-grading-does-and-does-not-protect).
