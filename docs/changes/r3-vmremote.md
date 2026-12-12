### kr-remote: live start and result, fewer xdist workers, parallel doctor, warm exec slots

- A job puts `spec-live` and `started_at-live` to S3 at start, and `result-live` after its last phase update (before
  `exit_code-live`). Best effort and scrubbed like the other live objects; readers can use them once they look for them.
- Each job exports `PYTEST_XDIST_AUTO_NUM_WORKERS=max(2, ceil(cpus / running jobs))` unless it is already set, so
  `pytest -n auto` in overlapping jobs stops oversubscribing the VM.
- `kr-remote doctor` runs its checks in a thread pool with one shared workload token; same JSON keys and 20 s timeouts.
  Measured with 0.5 s fake latencies per call: 4.5 s before, 1.5 s after.
- `kr exec` jobs use up to 8 numbered workspace slots per repository (slot 0 keeps the old folder, the others end in
  `~N`) instead of one shared workspace and then a cold folder, so overlapping test jobs keep `node_modules` and `.venv`.
