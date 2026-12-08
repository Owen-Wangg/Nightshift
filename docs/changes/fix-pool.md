### Fixed (kr pool, kr shard)
- `kr shard` cancels the job on a pooled session whose shard did not pass or fail cleanly, removes the session from the pool and stops it, so a dead or busy session no longer looks alive. If the stop fails, the session record stays and kr prints `kr stop --session <id>`.
- `kr pool start` keeps the record of a session that failed to warm and could not be stopped, and tells you the `kr stop` command. Ctrl+C stops the sessions that are not in the pool yet.
- The pool busy check reads the jobs saved on disk, so a job recorded by another kr process counts.
- A healthy session is free to claim as soon as a shard releases it, so back-to-back `kr shard` runs reuse warm sessions. The claim window restarts when the job is recorded.
- `pool.json` stores the repository each session was warmed for, and `kr shard` takes matching sessions first.
