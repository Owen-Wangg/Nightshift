### Added (ns eval)
- `ns eval list`, `ns eval setup` and `ns eval run` measure the agent on eight fixture tasks under `evals/tasks`. Each task has tests the agent never sees; they are copied in when the pushed branch is graded on your machine.
- `ns eval run` refuses to start without `--yes`, and refuses when the sum of the per-task dollar caps is above `--max-usd-total` (default 10). Every Claude job gets its task's cap as `--max-usd`.
- The table shows pass or fail, estimated cost, time and turns for each task. Kiro jobs show `-` for cost. The results JSON (schema version 1) is written to `evals/results/`.
- `ns eval setup` publishes each fixture as the branch `eval/<id>` of a repository you own. It never forces a push; a changed fixture goes to `eval/<id>-v2`.
- No result is published yet. See `docs/evals.md` for the limits and for what grading does and does not protect.
