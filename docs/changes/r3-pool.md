### Pool top-up and shard sessions: no console windows, no phantom top-ups, no dirty reuse

- The detached top-up (`kr pool start`) on Windows now uses `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`, so every claim no longer flashes console windows for the child's git and aws calls.
- The top-up child writes its output to `pool-topup.log` next to `pool.json`; a broken profile or path is now visible.
- `pool-topup.json` is written only after the child started, so a failed spawn no longer shrinks the pool for 5 minutes.
- `kr shard` gives a cold session to the pool only when its shard passed; a failed run's files are not reused.
- `kr shard` reads `output-final.log` first and no longer polls the lagging `output.log` (up to 24 s saved per shard).
- `busy_sessions` reads the S3 job state of all sessions in parallel (faster `kr sessions`).
