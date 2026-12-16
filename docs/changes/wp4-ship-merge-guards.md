### Ship and merge guards

- `ns merge` and `ns ship` exit 1 (not 2) when the merge could not run, so scripts can tell it from a usage error; 7, 8 and 9 are unchanged.
- A glob such as `agent/*` no longer merges `agent/integration-*` branches; they are listed in `skipped`. Name one explicitly to merge it.
- `ns ship` git calls no longer prompt or hang: no stdin, `GIT_TERMINAL_PROMPT=0`, timeouts (60 s `ls-remote`/`fetch`, 120 s `push`) with a "run `gh auth login`" error. The leftover-branch check of `ns flow` gets the same guards.
- After a failed PR merge `ns ship` says to use a new `--into` and prints the branch to delete. A session `ns ship` started is stopped on success; after a failure it prints `ns stop --session ID`.
- Tests for the VM merge job (`Merger`, `main`) against local bare repositories.
