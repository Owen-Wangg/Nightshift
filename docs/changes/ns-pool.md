### Added (ns pool)
- `ns pool start N`, `ns pool status` and `ns pool stop` keep warm sessions: each is started in parallel, runs a trivial job and gets the exec workspace of the current repository with `ns/.venv` synced.
- `ns shard`, `ns run --new-session` and `ns exec --new-session` take an idle pool session first and start a cold one only when none is free. `ns shard` never stops pool sessions; `ns stop --all` stops them. Idle pool sessions bill until the 1 h idle timeout or `ns pool stop`.
