# Unique job ids in tests

`kiro/ns-remote` sweeps every process whose environment holds `NS_JOB_ID=<job>` when a job ends. Two suites on one VM that share a fixed id could kill each other (exit 143).

## How the at-risk tests were found

A temporary hook on `subprocess.Popen` (not committed) logged every test that started a real job process (`start_new_session`) or set `NS_JOB_ID`, over one full run. The real sweep, `sweep_job_processes` through `run_job_process(..., job_id=...)`, was reached only by tests that already build unique ids:
`test_heartbeat_live.py` (`_unique`), `test_live_runner.py` (`uid`) and `test_runtime.py::test_sigterm_stops_the_job_group_and_records_143` (`job-term-<pid>`). Every other real-process test passes no job id, so no sweep runs.

## Helper

`unique_job_id(later_by=0)` in `ns/tests/conftest.py` returns `j%Y%m%d-%H%M%S-<6 hex>`. The hex part is a hash of pid, a per-process counter and `time_ns`. It matches the ids `ns-remote` creates and `JOB_ID_PATTERN` (`^[A-Za-z][A-Za-z0-9_-]{0,63}\Z`). `later_by` shifts the clock, for a job that must sort after another (the worktree prune compares ids as strings).

## Changed

These tests ran real git or wrote real job folders and worktrees under a fixed `j2026...` id. Each id is now a module constant (`JOB_n = unique_job_id()`), and every assertion compares against that constant. No assertion was loosened.

- `test_claude_runtime.py`: job folders, `/work/<id>` paths, resume checks.
- `test_low_items.py`: job folders and worktrees. `JOB_6` and `JOB_7` use `later_by`, since the prune ignores job folders that sort before the oldest worktree.
- `test_git_calls.py`: `import_bundle` with real git and `refs/ns/jobs/<id>`.
- `test_ns_remote_crash_marker_and_patch_caps.py`: `import_patch` with real git.

## Left alone

- Already unique: `test_heartbeat_live.py` (the `j20261203-225737-7fcd` literal in line 171 only formats a heartbeat, no process), `test_live_runner.py`, the `job-term-<pid>` test in `test_runtime.py`.
- Only parse, format or compare ids, everything else mocked or in-memory: `test_office*.py`, `test_commands*.py`, `test_client.py`, `test_engine_client.py`, `test_fan_wait_r3.py`, `test_fuzz_parsers.py`, `test_extras.py`, `test_shard.py`, `test_pool_r3.py`, `test_r4_flow_shard.py`, `test_r4_commands.py`, `test_r5_laptop.py`, `test_speed_session.py`, `test_cost_controls.py`, `test_runner_reliability.py`, `test_handoff.py`, `test_job_phases.py`, `test_diff_summary.py`, `test_commands_audit_fixes.py`, `test_imp_gitlocal_office.py`.
- `test_ns_remote_hardening.py`, `test_speed_jobstart.py`: `cmd_import_bundle` with `JOBS_DIR` in `tmp_path` and git, S3 and cache mocked. No process, no sweep.
- Short ids such as `job-e` or `job5` in `test_runtime.py`, `test_durable_results.py`, `test_remote_*.py`: `run_job_process` is replaced, or called without a job id, so nothing is swept. Not in the `j...` form.

## Verification

Two copies of `uv run pytest -q -n auto -p no:cacheprovider` ran at the same time: both exit 0 (4791 passed, 90 skipped each). `uvx ruff check .` passes. An earlier run showed two `test_low_items.py` failures from id ordering; `later_by` fixed them.
