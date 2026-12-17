### ns pool top-up starts again

- The detached top-up after a pool claim put `--profile` and `--region` before `pool start`, so the child exited with `invalid choice` and the pool was never refilled (seen live). The options now follow the subcommand; a test parses the command line with the real CLI parser.
