# Verify speed audit findings 2 to 6

Base: `6b5e2d1`. Machine: this VM (8 cores, aarch64, Python 3.9 system / uv 3.10 for tests). No AWS or GitHub access, so every network phase is **not measured**. Where a latency had to be assumed it is injected and labelled "simulated".

## Phases of job start, real commands on this VM

| Phase | Time |
|---|---|
| bare `python3 -c pass` | 19 ms |
| `import boto3` + `boto3.client('bedrock-agentcore')` (one fresh process, as `fetch_api_key` and each helper call do) | 240 to 249 ms |
| `ns-remote --help` process start | 61 ms |
| `bash run.sh --help` | 3 ms |
| local `git clone --bare` / `fetch` / `ls-remote` / `worktree add` of this repo | 10 / 8 / 3 / 40 ms |
| Token Vault calls, GitHub clone/fetch, `api.github.com` check, S3 Files mount | not measured |

Finding: the fixed CPU cost of each Token Vault call is about 250 ms (fresh Python plus boto3), independent of network. That confirms audit finding 2's "about 0.36 s" order of magnitude (0.25 s here). Local git work is under 100 ms, so start time is dominated by the credential and network phases, not by local steps.

## Finding 2: serial Token Vault round trips

Measured with stand-ins that do the same work as the real code: `helper` = fresh Python, boto3 client, `get_workload_access_token` + `get_resource_api_key` against a local fake endpoint (injected latency per call); `check` = helper + a fake `curl` that sleeps 250 ms. 3 runs each, medians; run-to-run spread was under 15 ms. `run.sh` itself was not sourced for the timing (the guard blocked that command), so the numbers show the structure, not `run.sh` end to end.

| Injected latency per Token Vault call | fetch key alone | GitHub check alone | Before (serial) | After (overlapped) | Saved |
|---|---|---|---|---|---|
| 0 ms | 250 ms | 500 ms | 760 ms | 520 ms | 240 ms |
| 150 ms | 555 ms | 805 ms | 1360 ms | 810 ms | 550 ms |

After the change the start waits for the slower of the two. The saving equals the shorter one (the key fetch). Real GitHub and Token Vault latency will raise it. Against the recorded median start of 13 s this is about 2 to 5%, so it is real but small.

Change (`kiro/run.sh`): for `chat` and `resume`, `check_github_token` starts in the background before `fetch_api_key`. Its stdout and stderr go to temp files and are replayed after the key check, then the job exits with the check's status (exit 4 on a 401 is kept). If the key fetch fails (exit 3) the background check is killed and its files removed. Behaviour difference: the "[auth] Fetching" and `[github]` lines are no longer interleaved with the check's output being produced live; ordering in the log stays key lines first, GitHub lines second.

Not done: the audit's option (a), git's `credential-cache` ahead of the helper. It would cut the 4 to 6 helper calls git makes in `prepare()` (about 250 ms CPU each, about 1 to 1.5 s). I could not verify that `git-credential-cache` ships in the runtime image, and testing it needs the credential path the guard blocks, so it is left as a recommendation. It needs a Dockerfile change and an image build.

## Finding 3: pool ignored on the normal path

Not prototyped (not asked) and not measurable here: it needs live AgentCore sessions. The code reading in the audit (`commands.py` `work_session` calls `claim()` only when `new`) is unchanged. Unverified.

## Finding 6: housekeeping on the start path

2000 synthetic job folders (recent mtimes, so nothing is deleted and the full scan is measured), `ns-remote` loaded as a module. Time the `start` response waits for the prune work:

| | Before (inline prune) | After (`spawn_housekeeping`) |
|---|---|---|
| local disk, real | 12.4 to 13.6 ms | 1.3 to 1.6 ms |
| second start within 10 min (marker hit) | 12 ms (always runs) | 0.0 ms |
| shared mount, **simulated** at 1 ms per stat / listdir / open | 2147 ms | 3 ms |

The audit's lower bound holds: on local disk the prune is 13 ms, so the saving there is about 11 ms. The simulated 1 ms/operation figure is an assumption, not a measurement of S3 Files; if the mount is that slow, a 2000-folder job store costs about 2.1 s on every `start` and `start-many`, and the change removes it. Verify the real per-operation cost on a runtime with `time ns-remote _prune` before relying on the number.

Change (`kiro/ns-remote`): `cmd_start` and `cmd_start_many` call `spawn_housekeeping()`, which touches `$WORK_ROOT/.ns-housekeeping` and starts `ns-remote _prune` detached (`start_new_session`, no inherited pipes). It skips when the marker is younger than 600 s. It never raises. The new hidden `_prune` subcommand runs `prune_old_jobs()` and `prune_finished_worktrees()`.

Behaviour differences to know about:
- Pruning now happens at most every 10 minutes and after the start response, so an old job folder can live up to that much longer.
- The marker is on the session's local disk (`WORK_ROOT`), so each session prunes independently, as before.
- A prune running while a new job starts is the same race as before (the passes already skip running jobs and in-use worktrees); I did not add locking.

## Findings 4 and 5

Not in scope of this task; not measured.

## Tests

`cd ns && uv run pytest -n auto -q`: 3548 passed, 158 skipped. Python 3.10 run of `test_ns_remote_locks_and_atomic_files`, `test_runtime`, `test_audit_run_guard`, `test_live_runner`: 148 passed.

Tests changed because the behaviour changed:
- `test_ns_remote_locks_and_atomic_files.py`: the "start prunes after the job is placed" test now asserts `spawn_housekeeping` runs after `start_job` and no inline prune happens. New tests for the marker interval, the detached flags, a failing spawn, and `_prune`.
- `test_runtime.py`: the `ns_remote` fixture sets a fresh marker so tests do not spawn a process. The "runs on start" test now checks that start leaves the old folder and that `housekeeping()` removes it.
- `test_live_runner.py`: clears the marker before the third start and waits (up to 15 s) for the detached prune.
- `test_audit_run_guard.py`: new source-order test for the overlapped check.

No test was weakened or skipped. Not covered by a test: an end-to-end `run.sh` run with a failing check overlapped with a slow key fetch (only the source order and the existing helper tests).

## Blocked by the guard

- `git credential-cache` probe: "ns-guard BLOCKED: git credential (GitHub token helper) cannot be run from the agent shell".
- A benchmark script that sourced `run.sh`: "ns-guard BLOCKED: reading the process environment (/proc/*/environ, $KIRO_API_KEY) is not allowed". I did not retry by another route; the finding 2 table uses stand-ins instead.
