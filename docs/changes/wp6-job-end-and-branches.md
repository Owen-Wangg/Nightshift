### Job end, stale branches and long prompts

- A stalled shared disk or S3 can no longer keep a finished job "running": the local exit code is written first, the shared write has a time limit, and S3 calls time out after 5 s (connect) and 10 s (read).
- The job log says `saving your work...` when the agent stops, and the whole end of the job counts against the shutdown budget.
- A re-run with the same branch name after `ns ship` no longer fails on a leftover local branch, and a fix round can continue on a branch a finished job still holds.
- The safety branch no longer deletes the repository's own `.kiro` settings, hooks and agents.
- A prompt over about 100 KB is rejected with a clear message; `ns resume` says "no such job" or "never started a workspace"; `CLAUDE.md` links that stay inside the repository are read as project notes.
