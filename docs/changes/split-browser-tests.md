### Changed (Chromium tests)
- `kr/tests/test_office_browser.py` keeps only the fixtures and helpers. Its 22 tests moved to `test_office_browser_log.py`, `_page.py`, `_session.py`, `_modules.py` and `_input.py` (42 to 53 s each), so `kr shard` can spread them over more VMs. `kr/.kr-shard-weights.json` has the measured seconds.
