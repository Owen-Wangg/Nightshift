### Added (result.json usage)
- `result.json` now records `engine` (`kiro` or `claude`), `model` (the job spec's model, or null) and `usage` with `cost_usd`, `cost_source`, `turns` and `duration_ms`.
- For Claude jobs the usage is the sum of every `[claude] result` line in the log, so a throttle retry counts all its attempts. `cost_source` is `reported`; it is `unknown` (with null numbers, never 0) for Kiro jobs or when no result line exists.
