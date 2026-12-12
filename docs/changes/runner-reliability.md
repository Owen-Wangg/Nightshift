### Runner reliability: throttling, worktree race, time-limit warning

- Engine throttling (`ClientThrottleError`, `ThrottlingException`, `Too Many Requests`, 429, rate limit) is retried up to 3 times with exponential backoff and full jitter (up to 20 s, 40 s, 80 s, at most 3 min), and only when the failed attempt made no commits and changed no files. The log gets `[kr] engine throttled, retry N of 3 in S s`, or a `not retrying` line when the workspace changed.
- `git worktree add`, `prune` and `remove` on one shared bare repo run under a file lock (2 min timeout) and retry once on the `could not open worktrees/JOB/gitdir` race, so jobs starting in the same second no longer fail.
- A job logs a warning 30 and 10 minutes before its time limit and puts `time-limit-live` to S3; `kr status` notes a running job within 30 minutes of its limit. The kill and safety-branch behaviour is unchanged.
