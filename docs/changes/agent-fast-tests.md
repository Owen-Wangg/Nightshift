### Changed (tests run in parallel by default)
- `pytest-xdist` is in the `ns` dev dependencies (`uv.lock` updated) and `addopts = "-n auto"` runs the suite in parallel: about 45 s instead of 200 s on 8 cores. Use `-n0` to run in one process.
- The Chromium tests are fastest with `-n 6` on 8 cores (5 min 35 s; `-n 4` 7 min 28 s, `-n 8` 5 min 52 s). The numbers are in `docs/modification-guide.md`.
