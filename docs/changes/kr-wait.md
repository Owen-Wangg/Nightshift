### Added (kr wait)
- `kr wait JOB... [--timeout MIN] [--any] [--all-running]` blocks until jobs end, reading the same S3 objects as `kr status`, prints one row per job and exits 0 only if all exited 0. Ctrl+C exits 130 and does not cancel the jobs.
