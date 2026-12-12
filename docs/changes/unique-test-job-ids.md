### Fixed (tests)
- Tests that run real git or write job folders now build their job ids with `unique_job_id()` in `kr/tests/conftest.py` instead of fixed literals, so two suites on one VM never share an id that `kr-remote` sweeps by `KR_JOB_ID`.
