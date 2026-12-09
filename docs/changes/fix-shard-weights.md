### Fixed (kr shard)
- `kr shard` reads each finished shard's log from its session before the S3 copy, which lagged and left the pytest summary and `--write-weights` durations empty.
- `kr/.kr-shard-weights.json` is checked in with measured Chromium file times, so `kr shard` balances the browser suite.
