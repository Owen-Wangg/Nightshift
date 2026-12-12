### Faster polling and job starts in kr wait, kr flow and kr shard

- `kr wait` and `kr flow` check a job again after 1 s instead of 3 s, then back off 1, 2, 4, 8 s up to their usual interval. `kr fan` keeps its pace.
- The exit code is read from `exit_code-live` and `exit_code` at the same time. The old-runtime fallback and the read-failure limits are unchanged.
- `kr flow` starts the command jobs of a batch on a small thread pool. Each job is still recorded before it is started, saves of the job list are serialised, and results keep the request order.
- `kr shard` wakes each shard's session while the snapshot is built and uploaded.
