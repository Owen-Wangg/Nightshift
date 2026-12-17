### Fixed (ns ship)
- `ns ship` fast-forwards the fork's `main` to the upstream's (no force) or stops, so the tested tree is what lands.
- `gh pr merge` gets `--match-head-commit` with the tested head, so later pushes cannot land untested.
- `cmd_merge` fills an optional `result_out` dict with the merge result; `ns ship` deletes only branches reported as merged, plus the integration branch.
- An existing open PR for the same head is reused. A failed PR merge prints `PR open: <url>`, and a failure after the merge prints recovery commands.
- The fork is resolved from the `origin` remote instead of a bare `gh repo view`.
