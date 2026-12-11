### Added (contributor tooling)
- `tools/check.sh` runs the pre-merge checks (pytest on 3.11 and 3.10, ruff, cfn-lint, Bandit, `test-guard.sh`, ShellCheck) in parallel, with one output file and one summary line per step.
