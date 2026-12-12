### Runtime: stale markers, final-log size, exec slot sweep, launcher flags

- `kr-remote`: a job marker counts toward `-n auto` sharing only while its job is alive (fresh heartbeat or live process) or younger than 15 minutes, so markers left by killed jobs no longer cut the xdist workers for a day.
- `kr-remote`: `output-final.log` gets `log-size` equal to its body length when the whole log was put, so a log whose secret was redacted no longer looks capped to `kr logs` and `kr wait --report`.
- `kr-remote`: housekeeping removes exec workspaces 1 to 7 that were unused for 24 hours and are not locked. Slot 0 is kept.
- `run.sh`: the Claude engine adds `--exclude-dynamic-system-prompt-sections` (and `--system-prompt-snapshot off` on resume) when `claude --help` lists them; both engines unset `KR_PHASE_FILE` after the last stamp so a nested `run.sh` cannot add stamps to the job's phases.
- `agent.md`: Speed rules ask for the opening reads in one Bash call and for commit, push and `ls-remote` in one call; the test bullets are merged.
