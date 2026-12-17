### Chromium warm-up and warm venv lock: no leftovers, no endless wait

- `kiro/warmup.py`: the Chromium warm-up runs in its own session (`start_new_session`), kills the whole process group
  after the run or a timeout, uses a throwaway `--user-data-dir` in a temp folder (removed afterwards) and
  `--no-first-run`. No orphan helpers (about 150 to 300 MB) or stale `SingletonLock` reach the user's job.
- `merge_remote.run_test_command`: the warm venv flock is polled with `LOCK_NB`, prints
  `[merge] waiting for another test run (venv lock)` once and gives up after 120 s (`NS_VENV_LOCK_WAIT`), then runs
  with a fresh private venv that is deleted afterwards. Before a run, editable installs whose worktree was deleted
  by an earlier merge are dropped from the warm venv, so `uv` reinstalls them instead of using a dangling `.pth`.
