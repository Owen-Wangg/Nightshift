### ns ship needs --test (breaking) and merge safety fixes

- **Breaking:** `ns ship` now requires `--test CMD`, or `--no-test` to ship untested. The two are mutually exclusive. `--no-test` prints a warning and writes it into the PR body. Scripts that ran `ns ship` without `--test` must add one of them.
- `ns ship` refuses to open or merge the PR unless the tests ran and exited 0.
- `ns merge` and `ns ship`: a named (non-glob) branch that is not on the fork now fails with exit 2 instead of being skipped. A glob that matches nothing still only warns.
- `ns ship` deletes only `agent/*` branches and the integration branch after the merge, never the fork's default branch or other names.
