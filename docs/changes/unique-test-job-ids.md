### Fixed (tests)
- Tests that run real git or write job folders now build their job ids with `unique_job_id()` in `ns/tests/conftest.py` instead of fixed literals, so two suites on one VM never share an id that `ns-remote` sweeps by `NS_JOB_ID`.
