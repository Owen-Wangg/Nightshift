### Throttled jobs retry on the same engine

- A `kr run` or `kr resume` job that stops with `engine_unavailable` reason `kiro-throttle` or `bedrock-throttle` is now retried on the same engine, up to 2 times, after about 30 s and 90 s plus jitter (never longer than the job timeout allows). Each retry continues the same conversation with a short note to carry on, and logs `[kr] engine throttled, retry N of 2 in S s`.
- Other reasons (credits, auth, quota, denied), normal failures and `kr cancel` are never retried. `result.json` gains `engine_retries`. `KR_THROTTLE_RETRIES` sets the count; 0 turns retries off.
