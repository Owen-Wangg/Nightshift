### Changed (ns status, wait, logs)
- `ns status` shows TIME (run time) and COST (`~$0.42`, `-` when unknown, running or Kiro) columns, a WHY column for failed jobs, and a `Today: $X across N jobs; M not priced` line.
- `ns logs` and `ns wait --report` print one cost line; `ns status --json` always has `engine` and adds `exit_code`, `duration_s`, `cost_usd`, `cost_source`, `failure_code`, `failure_reason`.
- `ns status --running` includes stale jobs; `--failed` says how many stale jobs it left out.
- Fan files ignore trailing blank lines; prompt files and stdin accept UTF-16 with a byte order mark, and other encodings get a "save as UTF-8" message.
- `ns wait` uses the young-job shortcut again (job ids are parsed correctly); handoff hints use the progress stream, so PowerShell 5.1 no longer reports an error record.
- `ns migrate` no longer fails on a read-only old folder and warns when `KR_CONFIG_DIR` is set.
- Hints in the remaining client modules say `ns` instead of `kr`; "not a git repository" tells you to `cd` into a repo or `git clone` one.
