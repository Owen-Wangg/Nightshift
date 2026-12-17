### Added
- `ns run`, `ns resume` and `ns fan` take `--max-usd N` (Claude only, a number above 0). It goes into `spec.json` as `max_usd`; the runtime passes it to Claude Code as the per-job budget (`NS_CLAUDE_MAX_USD`). `ns fan` first prints the worst case, jobs x cap.
- `ns logs` and `ns wait` exit 125 for a job that was stopped (its session ended) instead of 1, so a script can tell a lost job from a failed one. `ns wait` still exits 1 when any job failed.

### Fixed
- A developer who set up only one engine gets it as the default engine.
- `--engine` and the handoff offer refuse an engine the developer did not set up, and say that `ns keys` adds it.
- A handoff (`ns resume JOB --engine OTHER`) keeps `--protect-tests` and the role of the old job.
- `ns fan --stop-when-done` prints the engine-unavailable hints on every way out, not only when all jobs finished.
- `ns fan --stop-when-done` no longer waits up to 60 s for a job whose `output-final.log` is already in S3.
- `ns logs` does not reconnect 20 times when it is offline, the login expired or access is denied. It stops at once, and after 2 minutes of failed reconnects.
- `ns wait` stops at once on an expired AWS login and prints the login hint once. `ns logs` and `ns status` print it once, too.
- Offline messages no longer show raw S3 URLs.
