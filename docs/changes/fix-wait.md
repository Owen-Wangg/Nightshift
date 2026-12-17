### ns wait ends on stopped jobs and exits 124 on timeout

- A job whose session ns knows is stopped, or whose heartbeat is stale and whose session is no longer probably alive, now counts as ended (failed). So does a job with no heartbeat for 3 times the stale threshold (270 s). Before, `ns wait` could poll for about 8 hours after `ns stop`.
- `--timeout` now exits 124 instead of 1, so a script can tell "still running" from "failed".
