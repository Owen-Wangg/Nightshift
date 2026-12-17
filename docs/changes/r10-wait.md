### ns wait no longer calls a running job stopped

- `ns wait` reported a job `stopped` (exit 1) after 270 s without a fresh heartbeat, using S3 alone, even while the job ran. A stale job is now shown as `stale` and waited for.
- It counts as `stopped` only when ns stopped its session, the live session reports it `stopped`, or the heartbeat is older than 15 min (the `ns fan` limit). ns's own idle estimate is no longer used.
- `ns wait --help` now says `--timeout` exits with 124, as the code does.
