### kr wait: old-image reports, session asks off the poll loop

- `kr wait --report` on an older image (no `result-live`/`spec-live`) shows the `output.log` tail instead of an empty report; a newer runtime does the same once its settle time is over.
- A stale job's session is asked once on a background thread, then again after 20, 60 and 180 s; other jobs keep polling while a session boots.
- The heartbeat is not read for a job younger than 5 s.
- The S3 client allows 32 pooled connections (no "Connection pool is full" warnings with 4+ jobs).
- Timeouts, poll pace and the read-failure counter use a monotonic clock.
