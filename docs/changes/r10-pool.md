### Pool stop and busy check

- `kr pool stop` stops every session id in pool.json, even when state.json is unreadable or has no record for it, and forgets an id only after it was stopped (or was rejected as malformed, or state.json lists it as stopped). A failed stop keeps the id and prints `kr stop --session`.
- `kr pool start` and `kr pool status` refuse when state.json is unreadable instead of treating the pool as empty and dropping its ids.
- A pool session is no longer called idle after 900 s without S3 heartbeats while the live session still reports the job running.
