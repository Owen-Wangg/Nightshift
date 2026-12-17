### Faster `tools/check.sh --all` and isolated test config

- Tests no longer write the real `~/.kiro-remote/pool.json`: an autouse fixture points `NS_CONFIG_DIR` at a temp dir (removes flaky `test_shard` failures and fake sessions in a developer's warm pool).
- `tools/check.sh` starts lint, both pytest runs and the guard test together; workers are split 3 / 3 / 2 on 8 cores (`NS_CHECK_NDEFAULT`, `NS_CHECK_N310`, `NS_GUARD_TEST_JOBS` override).
- `test_guard_hook.py` and `test_guard_improvements.py` (they run `run-guard.sh` under `/usr/bin/python3`) are skipped on Python 3.10; the launcher and fuzz files stay, they run `guard.py` with the test interpreter.
- `kiro/guard/test-guard.sh` compiles `guard.py` to a pyc in a temp copy of `hooks/` and tests that, as the image ships it.
