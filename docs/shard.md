# ns shard

`ns shard` splits one pytest run across several microVMs. It starts N `ns exec` style jobs together, each in its own new session and each running your command on its own slice of the test files. It waits for all of them, prints one table and exits 0 only if every shard passed.

```bash
ns shard --jobs 4 -- pytest -q tests
ns shard --jobs 4 -- cd kr '&&' uv run pytest -q -n auto
ns shard --jobs 4 "cd kr && uv run pytest -q -n auto"     # one quoted string works too
```

Put your command after `--`. A command with `&&`, `;` or `|` must be one quoted string, or have those words quoted as above.

## Options

| Option | Meaning |
|--------|---------|
| `--jobs N` | Number of microVMs, 1 to 32. With fewer test files than N, ns uses one shard per file and says so. |
| `--full` | Send the whole git history up front, as `ns exec --full`. |
| `--weights FILE` | JSON file with seconds per test file. Default: see [Balancing](#balancing). |
| `--write-weights [FILE]` | Measure the test times in this run and write them (default file `.kr-shard-weights.json` in the folder pytest runs in). Put `--` before the command when you leave FILE out. |
| `--timeout MINUTES` | Give up on a shard after this long (default 60). The job is cancelled and the shard counts as failed. |
| `--keep-sessions` | Do not stop the sessions afterwards. They keep billing until `ns stop --session ...`; ns prints each ID. |

`--profile` and `--region` work as for the other commands.

## How the command is rewritten

ns finds the first `pytest` (or `python -m pytest`, `uv run pytest`) in the command. A `cd DIR &&` before it sets the folder the test files are looked up in. Test paths among the pytest arguments (existing files or folders) are replaced by the shard's files; without a path ns uses `testpaths` from `pytest.ini`, `pyproject.toml`, `tox.ini` or `setup.cfg`, else `.`. A folder is searched for `test_*.py` and `*_test.py`, skipping hidden folders, `node_modules`, `venv`, `site-packages`, `build`, `dist` and `__pycache__`. Everything else (`-n auto`, `-k`, `-x`, ...) is kept. ns also adds `-rfE` so the failed test ids are in the log.

Each shard runs, for example:

```
cd kr && uv run pytest -q -n auto -rfE tests/test_a.py tests/test_c.py
```

Limits: a test id such as `tests/test_a.py::test_x` in the command is refused (ns splits by file). Options that take a value and are not in Nightshift's list could have that value mistaken for a path only if it names an existing file or folder. Anything after the pytest arguments (`&& echo done`) runs in every shard.

## Balancing

The split is deterministic: the same files, weights and N always give the same shards. Files are sorted by weight, heaviest first, and each goes to the shard with the least weight so far (ties go to the shard with fewer files, then the lower number).

The weights come from the first file that exists and is valid JSON, looked up in the folder pytest runs in and then in the repository root:

1. `--weights FILE` (an error if unreadable).
2. `.kr-shard-weights.json`, meant to be checked in.
3. `.test_durations` (the file `pytest-split` writes).
4. `.pytest_cache/v/cache/durations`, if some plugin wrote one there. pytest itself does not write timings to `.pytest_cache`.

The format is `{"tests/test_a.py": 12.5, ...}` (seconds). Keys that are test ids (`file.py::test`) are added up per file. A file with no known time gets its size in bytes times the seconds per byte of the files that have both; with no weights at all, the size is the weight (greedy split by size).

### Refreshing the weights file

```bash
ns shard --jobs 4 --write-weights -- pytest -q tests
git add kr/.kr-shard-weights.json     # in the folder pytest ran in
```

This adds `--durations=0 --durations-min=0` to every shard, adds up the setup, call and teardown seconds per file from the logs, and writes them. Files that were not measured keep their old value. The paths are the ones pytest prints, relative to its rootdir; keep the rootdir equal to the folder you run in. With `-n auto` the seconds are summed test time, not wall time, which is the right measure for balancing. Refresh it when files are added or tests change a lot; a stale file only makes the split less even.

## What it does

1. Plans the split locally (no AWS calls) and prints how many shards it uses.
2. For each shard, in parallel: opens a new session, sends your current changes as `ns exec` does, and starts the job. The jobs are recorded like `ns exec` jobs, so `ns status` and `ns logs JOB` show them.
3. If a shard fails to start, ns stops that session and tries once more in a new session. A second failure marks the shard `not started`; the other shards keep running.
4. Waits for each job's `exit_code` in S3 (checked every 5 seconds), reads its log, and stops that shard's session.
5. Prints one table (shard, files, time, result, pytest summary line), the failed test ids from all shards (`FAILED` and `ERROR` lines), and shards that did not finish. This goes to stdout; progress goes to stderr.

If you started a warm pool with `ns pool start N`, each shard takes an idle pool session first and opens a cold one only when none is free, so the 25 s cold start disappears and the repository's `kr/.venv` is already synced. Pooled sessions whose shard passed or failed are released, not stopped, when the run ends, and are free to claim at once; they bill until the idle timeout or `ns pool stop`. A pooled session whose shard did not finish cleanly (not started, error, dead, timeout, cancelled) gets its job cancelled, is removed from the pool and is stopped; if the stop fails, ns keeps the session record and prints `ns stop --session <id>`. Sessions warmed for this repository are taken first. With a pool, a session the run had to start cold is added to the pool when its shard ends instead of being stopped, but only when that shard passed: a cold session whose shard failed is stopped. Each claim triggers a background top-up of the pool; its output goes to `pool-topup.log` next to `pool.json`, and a warm-up requested in the last 5 minutes counts as already there (`KR_POOL_TOPUP=0` turns it off; see `ns pool` in the user guide).

## Exit code

| Code | Meaning |
|------|---------|
| 0 | Every shard ran and exited 0. |
| 1 | A shard failed, did not start, timed out or looked dead (no exit code and no heartbeat for 15 minutes, seen twice). |
| 130 | Interrupted with Ctrl+C. |
| 2 | Usage error, such as no pytest in the command or no test files. |

## Ctrl+C and billing

On Ctrl+C ns sends a cancel to every shard's job (as `ns cancel` does), then stops every session this run started and prints the table with those shards as `cancelled`. A second Ctrl+C skips the cancel and goes straight to stopping the sessions. ns stops only the sessions it started; it never touches your current session or others. If a stop fails, ns prints `ns stop --session ID` for it; it also stays in `ns sessions`, and ends at the idle timeout. If the ns process is killed (not interrupted), run `ns stop --all` or look at `ns sessions`.

## Cost and speed

Every shard is a separate microVM, each with a cold start of about 25 s and the upload of your changes. Measured on AgentCore (8 cores per VM): the ns unit suite takes about 200 s serial and 56 s of test time with `-n auto` (80 s with setup); splitting it over several microVMs with `-n auto` in each cuts the test time further until the setup and the largest single file dominate. The Chromium suite takes about 520 s with `-n 4` in one microVM. These are the numbers the feature was built for; the speed-up of `ns shard` itself has not been measured here.
