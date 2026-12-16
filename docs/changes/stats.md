### Repository facts

- New `tools/stats.sh` prints the repository's facts, all computed from the checkout: commit, test files, tests collected, guard cases passed and failed, lines of code, CLI commands, CI jobs and matrix, `requires-python`, coverage floor, IAM wildcard resources and commit count. `--quick` skips the pytest collection and the guard run, `--json` prints one JSON object, `--github` adds the merged PR count when `gh` is available.
- New tests pin README and docs numbers to the code: rounded counts of test files, tests, commands and CI jobs in the README, the default vCPU and memory, the 20 USD job cap, the supported Regions and the cold-start figure.
