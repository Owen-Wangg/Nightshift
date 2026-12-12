### Faster `tools/check.sh`

The fast lint steps (ruff, bandit, cfn-lint, shellcheck) now run first, then the
pytest runs and the guard test, so the pytest runs no longer compete with lint for
cores. A docs-only diff (every changed path under `docs/` or `*.md`) skips
`pytest-default`; `--all`, `CI=true` and `KR_CHECK_ALL=1` still run every step.
A lone pytest run gets every core.
