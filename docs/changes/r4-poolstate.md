### Pool state: running jobs stay recorded, faster `kr pool status`

- `State.save` no longer drops a job record started within the last 8 hours (the longest a session lives) when more than 100 are saved, so a long job's VM stays busy and a later `kr fan` or `kr run` is not put on it. Older records are evicted first.
- `kr pool status` checks the sessions in parallel (about one S3 round trip instead of one per session); row order is unchanged.
- `pool-topup.log` is emptied before an append once it passes 1 MB.
