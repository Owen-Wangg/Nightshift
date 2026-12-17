### Changed (agent tests)
- Inside a ns job, pytest now refuses an all-file Chromium run (more than 3 `test_office_browser*` files) with a hint to use one file or `ns shard`. `NS_ALLOW_ALL_BROWSER=1` overrides it. CI is unaffected.
- The speed rules in `kiro/steering/agent.md` no longer assume `cd ns`.
