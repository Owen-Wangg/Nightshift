### Docs match the code again (ns wait, logs, flow, pool, check.sh)

- `ns wait`: pace is 0.25 s for 10 s, then 1 s; a session is asked at most every 20 s and never past 8 h.
- `ns logs` reads `output-final.log` first; `ns cancel` on a finished job; `ns status` reads S3 first; `ns resume` skips known-ended sessions.
- `ns flow`: `pipefail`, `#` comment warning, `integrate-failed` for a skipped branch. `ns fetch` refuses `.git` members. `ns upgrade` waits up to 60 s for READY. `ns merge --test` with moved HEAD gives `status=error`.
- `ns fan --stop-when-done` polls S3 every 1 to 3 s (the guide said 3 to 15 s).
- Pool: only a passed shard joins the pool, `pool-topup.log`, 5 minute top-up window.
- Deployment guide: `BUILD_GENERAL1_LARGE`, layer cache, run `ns admin deploy-base` once.
- `NS_VENV_LOCK_WAIT`, `NS_CHECK_*`, the check.sh docs-only skip, exec slots, the longer secret filter lists (laptop and VM), the non-atomic main push of `ns ship`.
