### Fixed (kr flow)
- `kr flow` agents now use the same default engine as `kr run` (`KR_ENGINE`, else the engine saved by `kr engine`, else claude). Before, flow jobs always ran on kiro.
- `kr flow` reads a finished job's log from `output-final.log`, which kr-remote puts to S3 when the job ends, and falls back to `output.log` when the final copy is missing or cut short. Before, a test job's changed-file list could be missed because `output.log` reaches S3 about a minute late, and the flow stopped as unresolved.
