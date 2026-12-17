### CI: two test fixes

- The Windows stand-in for `fcntl` in `test_runtime.py` has a no-op `flock`, so the ns-remote worktree lock
  imports and runs there (ns-remote itself only runs on Linux).
- The guard fuzz test gives its long inputs 20 s of CPU instead of 7 s. The slowest input takes about 1.7 s on
  the VM and failed now and then on the slower GitHub runner.
- `test_sigterm_stops_the_job_group_and_records_143` uses a job id unique to its process. `tools/check.sh` runs the 3.12 and 3.10 suites at once, and the end-of-job sweep of one run killed the other run's job, which shares the `NS_JOB_ID` marker.
