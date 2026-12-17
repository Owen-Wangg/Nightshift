### ns-remote saves more unpushed work

- A failed safety snapshot no longer stops the push of branches that were already committed. The failure is still reported in `result.json`.
- Commits made on a detached HEAD are found even after the agent switched to a branch. They are pushed to `agent/safety-<job>-<n>`.
- An untracked nested git repository is skipped (it would have become an empty gitlink). It is listed under `skipped` and named in the log.
