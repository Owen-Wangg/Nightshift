### Changed (warm-up)
- `kiro/warmup.py` has two new last steps. `chromium` reads the playwright chromium tree and runs the browser once headless on `about:blank` (the first browser use of a fresh VM took 46 to 49 s, later ones about 1 s). `node-tools` runs `node`, `npx cdk --version` and `tsc --version` when present. Both start no command after the warm-up deadline and cap each timeout at what is left of it; a missing or failing tool is skipped.
- Tests: `ns/tests/test_warmup_parallel.py`.
