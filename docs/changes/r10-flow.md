### Flow: integrate, test pipes and comments

- `ns flow` no longer reports `integrated` when the merge script skipped a task branch (for example one with no commits ahead of the base). The flow stops as `integrate-failed` and names the branch.
- Test commands run with `set -o pipefail`, so `pytest | tail` fails when pytest fails.
- The manifest loader warns when a `#` comment is cut from a `prompt`, `goal` or `command` value. Quote the value or use a `|` block to keep the `#`.
