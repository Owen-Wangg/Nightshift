### Fixed (CI after #75)
- The guard caches the home folders and secret paths it checks for every word; a 50 000-word command took 3 s on 2 cores and timed out the fuzz test.
- kr-remote creates the allow-list folder with mkdir mode 0755 instead of chmod (bandit B103).
- Tests: the kr-remote fixture turns the allow-list off (Windows has no flock), and a run.sh test that needs the image's guard and home runs only on AgentCore.
- kr-remote: the live heartbeat thread's warnings can no longer appear after the job's `finished with exit code` line (a lock covers the final line and the stop signal); seen as a flaky test on CI runners without KR_BUCKET.
