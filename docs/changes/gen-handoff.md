### Added (engine handoff)
- A job that ends because its engine is unavailable (Kiro credits or monthly limit, Kiro throttling or API key, Bedrock throttling, quota or model access) is recorded in `result.json` as `engine_unavailable` and put to S3 as `engine-unavailable-live`. ns never switches engines by itself.
- `ns status` shows `no credits`, `throttled`, `no auth`, `no quota` or `no access` for such jobs and prints `ns resume XXXX --engine claude` (or `kiro`). `ns wait` and `ns fan` print the same hint.
- `ns resume JOB --engine OTHER [PROMPT]` hands the task to the other engine on the same branch, with a fresh conversation, the original prompt, a note and the last 30 output lines. `spec.json` and `result.json` record `handoff_from`.
- A foreground `ns run` or `ns resume` on a terminal asks `Continue on OTHER? [y/N]` when the engine stopped the job.

### Changed (engine handoff)
- `ns resume --engine OTHER` is no longer refused. The old regex credits hint is replaced by the recorded reason.
- The `--engine` help text names `claude` as the built-in default.
