### Stale branches from earlier jobs

- A re-run with the same branch names no longer fails with "branch already exists" or "couldn't find remote ref". `ns run` now refreshes the fork's remote-tracking refs (with prune) before the agent starts.
- Local branches that an earlier job left in the session's shared repository, that are no longer on the fork and that no worktree has checked out, are deleted at job start. Unpushed commits on such a branch are first kept under `refs/ns/saved/`. Branches a running job has checked out are never touched.
