### Faster, fewer false failures in flow, shard and doctor

- `ns flow` reads the tail of a capped `output-final.log` when the mount copy lags, so a long job no longer ends as "plan-failed" or "review-incomplete", or waits an extra minute.
- `ns shard` returns the session's log for a finished job even without a pytest summary, so a shard that crashed before pytest printed one no longer polls S3 for 3 to 24 s.
- `ns doctor` starts the runtime check once login works and runs it alongside the AWS checks (1 to 2 s faster); output is unchanged.
