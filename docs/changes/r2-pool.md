### Changed (kr pool speed)
- `kr pool start` boots each microVM in the background while the snapshot is built and uploaded, and builds and uploads one snapshot for all its sessions instead of one per session.
- After a claim, kr starts one detached `kr pool start` that refills the pool to the size of the last `kr pool start N` (idle sessions plus warm-ups already requested; never above 16). Set `KR_POOL_TOPUP=0` to turn it off.
- When a pool exists, `kr shard` puts its healthy cold sessions into the pool instead of stopping them, so the next run starts warm. `--keep-sessions` and a full pool behave as before.
