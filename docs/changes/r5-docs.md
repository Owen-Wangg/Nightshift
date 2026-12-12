### Docs match the code again (kr wait, logs, flow, pool, check.sh)

- `kr wait`: pace is 0.25 s for 10 s, then 1 s; a session is asked at most every 20 s and never past 8 h.
- `kr logs` reads `output-final.log` first; `kr cancel` on a finished job; `kr status` reads S3 first; `kr resume` skips known-ended sessions.
- `kr flow`: `pipefail`, `#` comment warning, `integrate-failed` for a skipped branch. `kr fetch` refuses `.git` members. `kr upgrade` waits up to 60 s for READY. `kr merge --test` with moved HEAD gives `status=error`.
- `kr fan --stop-when-done` polls S3 every 1 to 3 s (the guide said 3 to 15 s).
- Pool: only a passed shard joins the pool, `pool-topup.log`, 5 minute top-up window.
- Deployment guide: `BUILD_GENERAL1_LARGE`, layer cache, run `kr admin deploy-base` once.
- `KR_VENV_LOCK_WAIT`, `KR_CHECK_*`, the check.sh docs-only skip, exec slots, the longer secret filter lists (laptop and VM), the non-atomic main push of `kr ship`.
