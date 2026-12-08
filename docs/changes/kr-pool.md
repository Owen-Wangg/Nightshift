### Added (kr pool)
- `kr pool start N`, `kr pool status` and `kr pool stop` keep warm sessions: each is started in parallel, runs a trivial job and gets the exec workspace of the current repository with `kr/.venv` synced.
- `kr shard`, `kr run --new-session` and `kr exec --new-session` take an idle pool session first and start a cold one only when none is free. `kr shard` never stops pool sessions; `kr stop --all` stops them. Idle pool sessions bill until the 1 h idle timeout or `kr pool stop`.
