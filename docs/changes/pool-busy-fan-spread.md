### Warm pool keeps busy sessions and kr fan spreads jobs

- A pool or listed session that runs a job without an exit code now counts as alive (until the 8 hour limit). `kr pool start` no longer drops it from pool.json, `kr pool status` shows it as busy and `kr sessions` as probably alive. Only stopped or unknown sessions leave the pool.
- A pool session claimed by `kr shard` stays claimed while its files are imported, so a parallel run cannot take it.
- `kr fan --new-session` spreads the jobs over idle pool sessions, round robin, at most 3 jobs per session. Without a pool, or with no idle pool session, it starts one session as before.
- `kr shard` finds pytest only where a command starts (first word, after `env`, `uv run`, `uvx`, `python -m`), so `pip install pytest && pytest -q tests` is split at the right place.
