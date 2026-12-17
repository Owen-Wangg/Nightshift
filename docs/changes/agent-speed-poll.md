### Faster completion detection in `ns wait`, `ns fan --stop-when-done` and `ns flow`

Polls now read all jobs in parallel (8 threads) and start with short waits (3 s, 3 s, 6 s, then up to 12 s for wait, 15 s for fan, the flow poll interval for flow) instead of a fixed 12/30/15 s, so a finished job is noticed within a few seconds. Fan's longest wait drops from 30 s to 15 s. `exit_code-live` is still read first.
