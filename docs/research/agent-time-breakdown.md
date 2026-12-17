# Where the time goes in ns run jobs

Read-only analysis of the 25 most recent finished `ns run` jobs (mode `run`, with `result.json`, all from 2026-12-08; exec jobs and the jobs still running at analysis time are excluded). Ids below drop the `j20261208-` prefix.

## Method and limits

- `output.log` has no timestamps and no command text, so it only gives tool counts. Timing comes from `kiro-state/sessions/*/*/messages.jsonl` of each job: every `tool_call` and `tool_result` has a timestamp.
- Total, start and tail come from `result.json` (`ended_at - began_at`). Start is `began_at` to the first session event (median 13 s). The tail is 1 to 3 s.
- Tool time is `tool_result - tool_call`. Model turns are the session span minus all tool time (thinking, generation, queueing). Push is `git push` and `ls-remote` calls.
- Tests are every command containing `pytest` or `ruff`, plus `sleep N; tail log` polls (N of 10 or more) of background test runs. A command that bundles an edit and a test run counts as test, so tests are slightly overstated (docs-only jobs 94d9b0 and 4f868c).
- To 1st edit is session start to the first write (`fs_write`, `sed -i`, heredoc writer). "Full unit run" is a `pytest` call with no path, `::` or `-k`. "All-file Chromium run" is `NS_BROWSER_TESTS=1 ... tests/test_office_browser*.py`. Both are regex counts, not exact.
- Not measured: time inside a single test (no per-test output is kept), and waiting caused by AgentCore itself.

## Per job (seconds)

| job (j20261208-) | total s | start | to 1st edit | tests+waits | full unit runs | all-file Chromium runs | push | model turns | calls |
|---|---|---|---|---|---|---|---|---|---|
| 091553-b462b5 | 1627 | 12 | 73 | 1452 | 2 | 1 | 4 | 156 | 28 |
| 091559-b272ff | 2399 | 12 | 88 | 2004 | 9 | 1 | 3 | 374 | 53 |
| 091605-3eb2ce | 1770 | 12 | 107 | 1537 | 0 | 1 | 0 | 218 | 26 |
| 091611-9651f3 | 1692 | 12 | 53 | 1497 | 3 | 2 | 0 | 179 | 34 |
| 091617-39e9c6 | 1705 | 12 | 43 | 1467 | 1 | 1 | 4 | 217 | 38 |
| 091623-97fce4 | 4967 | 12 | 43 | 4765 | 1 | 4 | 4 | 183 | 33 |
| 091629-016192 | 3053 | 12 | 71 | 2659 | 3 | 1 | 0 | 377 | 60 |
| 091635-f87866 | 1574 | 13 | 58 | 1436 | 0 | 1 | 3 | 118 | 29 |
| 091641-01fe35 | 2200 | 17 | 91 | 2007 | 2 | 2 | 0 | 171 | 27 |
| 091649-3213d9 | 2127 | 12 | 91 | 1856 | 1 | 1 | 0 | 253 | 37 |
| 091655-cdbeb1 | 1656 | 10 | 64 | 1504 | 1 | 1 | 3 | 134 | 22 |
| 091703-fb3072 | 1758 | 9 | 91 | 1562 | 1 | 1 | 3 | 178 | 26 |
| 091708-b799e3 | 1561 | 13 | 62 | 1430 | 1 | 1 | 0 | 115 | 23 |
| 111322-834538 | 5808 | 7 | 527 | 5583 | 0 | 10 | 5 | 205 | 61 |
| 202752-4f466d | 97 | 26 | n/a | 0 | 0 | 0 | 6 | 54 | 33 |
| 202800-217d45 | 94 | 19 | 58 | 0 | 0 | 0 | 3 | 59 | 26 |
| 202808-170110 | 93 | 13 | 68 | 0 | 0 | 0 | 3 | 67 | 27 |
| 210728-3e9f83 | 1504 | 8 | 200 | 957 | 7 | 0 | 4 | 531 | 60 |
| 215020-4f868c | 547 | 25 | 31 | 454 | 2 | 0 | 3 | 63 | 12 |
| 215029-94d9b0 | 485 | 21 | 30 | 417 | 1 | 0 | 0 | 45 | 8 |
| 215036-ade7c1 | 1190 | 13 | 22 | 1076 | 3 | 1 | 4 | 93 | 25 |
| 225125-69f636 | 943 | 22 | n/a | 890 | 2 | 1 | 4 | 26 | 9 |
| 231744-e9cfa0 | 1534 | 21 | 1454 | 1450 | 5 | 3 | 0 | 60 | 15 |
| 231752-d2f523 | 461 | 17 | 146 | 162 | 3 | 0 | 0 | 279 | 28 |
| 231800-e1867a | 916 | 13 | 144 | 649 | 4 | 0 | 3 | 248 | 28 |

Jobs 4f466d, 217d45 and 170110 are research jobs (about 95 s, no tests). Job e9cfa0 was a test-timing task, so its first edit came at 1454 s.

## Totals (25 jobs, 41,761 s, median job 1,574 s)

| bucket | seconds | share |
|---|---|---|
| tests and waiting on tests | 36,814 | 88.2% |
| model turns (768 tool calls, mean gap 5.7 s) | 4,403 | 10.5% |
| start (clone, auth, guard) | 364 | 0.9% |
| other tools (edits, git, reads) | 73 | 0.2% |
| push | 58 | 0.1% |
| web (research jobs only) | 21 | 0.1% |
| tail (result write) | 28 | 0.1% |

Time before the first edit is not a sink: median 69 s (22 to 527 s, excluding e9cfa0), under 5% of any dev job. Push is 3 to 6 s per job.

Tests split by command type: Chromium commands 19,258 s (95 commands), unit `pytest` 5,957 s (99 commands, 47 full-suite runs, 16 on py3.10), `sleep` polls 11,380 s (52 commands), ruff 109 s (15 commands).

## Top 5 time sinks

1. **Chromium suite in the agent loop: 19,258 s of command time (46% of all time).** 33 all-file runs in 17 jobs, 10 of them in 834538 (integration/office5, 5,808 s, 5,583 s in tests). Only 20 of the 95 Chromium commands used `-n`, so most ran serially: 1,040 to 1,234 s per run in b462b5, 97fce4, 01fe35, b799e3 against about 180 s with `ns shard --jobs 8`. Fix: add to steering that agents run only their own `test_office_browser_m_<name>.py` plus `test_every_stub_module_registers`, and leave the all-file run to `ns shard` or CI. If the full run is needed, require `ns shard` or `-n 6`. Land `agent/split-browser-tests` (360 s file into 4 to 6).
2. **Sleep polling of background runs: 11,380 s (27%), 52 calls.** Examples: 834538 with 4,908 s in 15 polls, 016192 1,860 s, 3213d9 1,500 s, f87866 1,150 s, 9651f3 979 s. The agent starts a test with `nohup ... &`, then repeats `sleep 100; tail log`. Each poll adds a model turn, and the wait is mostly the same serial Chromium run as sink 1. Fix: one foreground command with `timeout` and `-n`, or `ns shard`, and a steering rule against `sleep N; tail` loops. The poll is cheap in tokens, but it hides how long the run takes and invites starting a second run.
3. **Re-running the whole Chromium suite after a one-line edit to a shared test file: about 4,400 s.** Four jobs edited the same lines of `test_office_browser.py` or `test_office_browser_m_ambience.py` (`sed -i '379s/"wall"\]/"wall", "NAME"]'`, `sed -i '43s/13/14/'`) and then re-ran all files: 97fce4 (1,049 s and 1,046 s), 01fe35 (1,234 s), b799e3 (1,065 s). Fix: make the stub-name list and the module count derive from `STUBS` (the m_ambience assert was already changed to `len(STUBS)` in b272ff), so no agent edits them. Then only the owned file needs a run.
4. **Unit suite: 5,957 s (14%).** 99 pytest commands, 47 full runs, mean 60 s per command. Only 19 used `-n`. ns-merge (3e9f83) ran 7 full runs (518 s). Py3.10 runs: 16. Examples: ade7c1 472 s for 3.12 plus 3.10 plus ruff in one command, 69f636 371 s, 4f868c 333 s. Measured target is 40 s with `-n auto`. Main already has `addopts = "-n auto"` in `ns/pyproject.toml` (commit c537d86, after these jobs), so the serial runs are fixed for new jobs. What remains is the repeated full runs: the pending `agent/fast-agent-steering` rule (targeted tests while iterating, one full run before push, py3.10 once) covers it.
5. **Model turns: 4,403 s (10.5%), 768 calls.** Heaviest: 3e9f83 531 s over 60 calls (8.6 s per gap), d2f523 279 s over 28 calls (9.6 s), 1e867a 248 s over 28 calls, research jobs (4f466d, 217d45, 170110) about 55 to 67 s each. Large heredoc edits and long reasoning before a push account for the long gaps. Fix: tell agents to batch related edits into one call, and keep the three steering files short (agent.md plus the two org steering files are loaded each turn, see `steering_inclusion` in messages.jsonl).

Sinks 1 to 3 are the same cost viewed three ways (a serial, repeated, polled Chromium run) and together cover 30,000 s or more of the 36,814 s test time. Fixing the Chromium loop is worth more than all other items together.

## Fixes by layer

| layer | change | expected effect (inferred from the numbers above) |
|---|---|---|
| prompt | name the owned test file and forbid the all-file run | removes most of the 19,258 s of Chromium command time |
| steering (`kiro/steering/agent.md`) | targeted tests, one full run, no `sleep` loops, py3.10 once. Needs `ns admin build-image` and `ns upgrade` | part of the 5,957 s unit time plus the polling turns |
| tooling | `ns shard` for all-file Chromium, `ns wait` instead of sleep polls | all-file run from about 1,100 s to about 180 s |
| tests | derive stub list and module count from `STUBS`, split `test_office_browser.py` | agents stop editing shared lines |
| image | pre-warm uv cache and Chromium (`agent/image-warm-cache`) | start is already 13 s, so only about 1% gain. Low priority |

Not worth doing: faster exploration, faster push, cheaper start. Together they are about 1.2% of time.
