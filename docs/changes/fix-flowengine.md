### Added (ns flow)
- The manifest takes an optional `engine` (`kiro` or `claude`): at the top level for all agent jobs, and on each task, on `planner` and on `reviewer` to override it. Fix rounds use the engine of their task, and `--resolve` uses the top-level engine. Without a key nothing changes. `--dry-run` shows the engine of each job.
