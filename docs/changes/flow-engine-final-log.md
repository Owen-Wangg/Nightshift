### Fixed (ns flow)
- `ns flow` agents now use the same default engine as `ns run` (`NS_ENGINE`, else the engine saved by `ns engine`, else claude). Before, flow jobs always ran on kiro.
- `ns flow` reads a finished job's log from `output-final.log`, which ns-remote puts to S3 when the job ends, and falls back to `output.log` when the final copy is missing or cut short. Before, a test job's changed-file list could be missed because `output.log` reaches S3 about a minute late, and the flow stopped as unresolved.
