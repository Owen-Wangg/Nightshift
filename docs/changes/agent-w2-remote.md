### Fixed (runtime, ns-remote)
- Engine-unavailable detection reads only lines the engine wrote (Claude's result error block, kiro-cli error lines), so agent text, tool commands and tool output no longer trigger a handoff offer. "not logged into" (GitHub CLI) no longer counts as a Kiro login problem, and `Could not retrieve KIRO_API_KEY` is `kiro-auth`.
- New reasons `bedrock-overloaded` (API 503/529) and `bedrock-auth` (expired or invalid AWS credentials).
- A handoff prompt carries the old log tail in a fenced block marked untrusted data, without `[tool]` lines and with secrets removed. Log copies uploaded to S3 are scrubbed of `KIRO_API_KEY`, GitHub tokens and token-shaped strings.
- A Claude job that stops at its `--max-budget-usd` records `reason: budget-exceeded` in `result.json`, still saves and pushes its work, and gets no handoff hint.
- The safety commit puts changed tracked files that match the secret filter back to their HEAD content and lists them as skipped.
- `ns resume` state saves only this job's Claude conversations, not other jobs'.
- The job timeout is capped by the rest of the 8 hour session (PID 1 start time, minus 30 minutes), so the job ends cleanly with its results saved. The age is approximate.
- An unexpected error in a job logs a traceback.
- The runtime reads `NS_BEDROCK_REGION`, `NS_BEDROCK_PROFILE_PREFIX` and `NS_CLAUDE_MAX_USD` (defaults `ca-central-1`, `us`) for Claude model ids and the doctor check.
