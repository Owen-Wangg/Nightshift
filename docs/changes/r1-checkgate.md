### Changed (tools/check.sh)
- `tools/check.sh` skips test-guard, shellcheck, cfn-lint and bandit when no file they cover changed, and runs Python 3.10 only on touched test files. Skipped steps are printed with the reason. `--all`, `CI=true` or `NS_CHECK_ALL=1` runs everything. The two pytest runs split the cores, and the longest steps start first.
