### Changed

- `ns upgrade --monthly-budget` on a stack whose cost guardrails were off now also sets both runtime activity alarm thresholds to fit the stack's `MemoryMiB` (12 and 128 GB-hours at 8192 MiB). Older stacks kept 32 and 192, which never fire for one session below 8192 MiB.
