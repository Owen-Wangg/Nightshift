### Check gate: lint first, docs skip narrowed, 5/5/5 split

- `tools/check.sh` skips `pytest-default` only when every changed path is under `docs/changes/` or `docs/research/`; steering, guide and README edits run the tests that read them.
- Lint (`ruff-ns`, `ruff-kiro`) runs first and a failure exits before any test step starts (about 50 s saved per lint failure). `--all` and `CI=true` still start every step at once.
- A `ns/src` change without a 3.10 test run adds a `py310-import` step: every `nightshift` module is imported on Python 3.10.
- Default workers are `cores * 5 / 8` each (5 / 5 / 5 on 8 cores) instead of 3 / 3 / 2.
- `test_live_runner.py`: job ids are unique per run (a fixed id let two concurrent runs sweep each other's jobs), clocks are monotonic, the `cli()` limit is 100 s.
- New `ns/tests/test_check_sh_behaviour.py` runs the script against a fake `uv`.
