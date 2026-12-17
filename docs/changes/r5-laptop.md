### r5 laptop commands

- `ns merge`: Ctrl+C after the merge already finished returns its real result (not 130), and the 130 path saves the session state.
- `ns doctor`: the runtime probe waits in 0.2 s slices (Ctrl+C works on Windows) and ends its short-lived session on Ctrl+C or an error.
- Thread joins in `ns exec` use short slices too (Ctrl+C on Windows).
- `ns status`: skips the S3 listing when your newest job on the session is under a minute old, and does not re-ask about ids the live session already answered.
- `ns exec` starts waking a probably-ended session while the git probe still runs (0.5 to 3 s on a cold start); the snapshot still waits for the probe and the secret scan.
- A wake that hits a start conflict retries after 0.5 s (was 1 s); throttling keeps 1 s.
- `--timeout` error text for `ns fan` now names `--wait` as well (the `--help` text lives in `cli.py`, not changed here).
