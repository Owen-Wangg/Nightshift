### check.sh runs the office Chromium tests for changed office files

- `tools/check.sh` has a `pytest-office-browser` step on a diff run: a changed `office_static/m-X.js` runs `tests/test_office_browser_m_X.py`; other office files run a 3-file smoke set.
- At most 3 files run, the rest are listed as left to CI. `-n` is `min(6, core share, files)`; `NS_CHECK_NBROWSER` overrides it.
- Without `playwright-cli` the step is skipped with an `ns exec` hint. `--all` and CI do not run it.
