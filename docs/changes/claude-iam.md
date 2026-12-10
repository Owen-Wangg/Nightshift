### Runtime role can call Claude on Bedrock

The runtime role may now invoke the three pinned Claude inference profiles (Sonnet and Haiku `ca.`, Opus `us.`) and the foundation models behind them in their destination Regions, only through those profiles. Calls to `global.*` profiles are denied. `kr admin build-image` includes the `claude/` folder, and `kr doctor` shows the installed Claude Code version and whether the default profile is readable. Run `kr upgrade` to apply the role change.
