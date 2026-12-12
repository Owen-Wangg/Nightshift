### Changed
- `OutputFilter.feed` now holds back only a suffix that could still be the start of the RC marker, so a line printed by the job shows at once instead of at the next block of output.
- Tests: `kr/tests/test_outfilter_latency.py`.
