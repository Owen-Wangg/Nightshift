### Per-job budget, throttle retries and the repo allow-list in ns-remote

- `--max-usd` now reaches the job: ns-remote validates `max_usd` (a finite number above 0), uses the smaller of it and the stack's `NS_CLAUDE_MAX_USD`, and logs the cap.
- A throttle retry gets only the budget that is left. With no saved conversation it runs the original task with `chat` instead of `resume`.
- `NS_THROTTLE_RETRIES` is now read from the runtime environment.
- Cleaning stale branches runs under the cache lock and keeps branches named in the result of a job younger than 2 hours.
- ns-remote creates `/run/ns-job` when it is missing. If the allow-list can't be written, the log says so and a failed fetch names it as the likely cause.
