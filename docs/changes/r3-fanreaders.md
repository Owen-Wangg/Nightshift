### Fan waits once; readers take the live objects first

- `kr fan --wait` with several sessions waits once in the main thread after all groups started: reports no longer interleave, Ctrl+C stops the wait, and a failed job (exit 1) is not hidden by a stopped group (125).
- `kr status`, `kr wait --all-running`, `kr handoff` (keeps `--protect-tests` and the role), `kr office` and `kr merge` read `spec-live` and `result-live` before the mounted `spec.json` and `result.json` (about 63 s earlier); older jobs fall back to the old files.
- A fan above the per-VM job limit without `--new-session` prints a hint about `--new-session` and `kr shard`.
