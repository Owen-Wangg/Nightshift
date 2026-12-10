### Fixed (CI after #75)
- The guard caches the home folders and secret paths it checks for every word; a 50 000-word command took 3 s on 2 cores and timed out the fuzz test.
- kr-remote creates the allow-list folder with mkdir mode 0755 instead of chmod (bandit B103).
- Tests: the kr-remote fixture turns the allow-list off (Windows has no flock), and a run.sh test that needs the image's guard and home runs only on AgentCore.
