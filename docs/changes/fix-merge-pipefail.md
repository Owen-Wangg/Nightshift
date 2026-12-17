### Fixed (ns merge)
- The `--test` command runs with `bash -o pipefail`, so `pytest | tail` now fails the merge when pytest fails instead of pushing.
