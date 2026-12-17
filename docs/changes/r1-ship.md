### ns ship: concurrent pre-flight checks

- `ns ship` now runs detect, the clean check, the main check (both fetches) and the base check concurrently, and wakes the session while they run. The merge job starts only after all pass; a session created for this ship is stopped when a check fails. Errors and messages are unchanged.
- One `gh repo view` now answers both the fork lookup and the default-branch check; a reused PR needs no extra `gh pr view`.
- ns merge confirms its push from `git push --porcelain` (a rejected ref fails the job) instead of a second `ls-remote`.
- Measured with 150 ms fake git/gh calls: pre-flight 1.50 s before, 0.92 s after.
