### Pool state: running jobs stay recorded, faster `ns pool status`

- `State.save` no longer drops a job record started within the last 8 hours (the longest a session lives) when more than 100 are saved, so a long job's VM stays busy and a later `ns fan` or `ns run` is not put on it. Older records are evicted first.
- `ns pool status` checks the sessions in parallel (about one S3 round trip instead of one per session); row order is unchanged.
- `pool-topup.log` is emptied before an append once it passes 1 MB.
