### ns ship checks the PR base and the tested sha

- `ns ship` refuses when the upstream's default branch is not `main`, when an open PR for the same head targets another base, or when the PR it created or reused does not target `main` or does not have the tested head.
- The summary says `Tests: passed` only when the test command ran and passed on the exact sha that was merged, and prints it as `tested sha`.
