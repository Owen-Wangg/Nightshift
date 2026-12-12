### Faster and more accurate (kr wait)
- `kr wait --report` no longer holds a report for up to 60 s when a job has no `output-final.log` (an older image, or a job that crashed early). It reports at once; only a runtime that writes the log promptly is given at most 10 s.
- A log that was scrubbed of a secret, or cut at the 8 MiB cap, is final and reported at once, not held as "still growing".
- A stopped job without a final log now shows the tail of `output.log` in its report.
- The `--report` summary line is the agent's own summary, never a `[kr]` or `[tool]` line.
- Polls run every 0.25 s for the first 10 s, then every 1 s (was 0.5 s to 3 s). The heartbeat is read in the same round as the exit code, finished jobs' logs are read in parallel, and a session's job states are asked at most every 20 s (never for a session past its 8 hour life).
