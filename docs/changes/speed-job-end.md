### Changed (ns-remote job end)
- A finished job now puts its complete log to S3 as `output-final.log` through the API (capped at 8 MB, else the tail), like `exit_code-live`, instead of only waiting for the S3 Files mount export.
- The runner writes `finished with exit code N` before the exit code, so the live log tail also contains it.
