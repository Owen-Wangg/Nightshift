### Client fixes: kr merge allow-list, kr fetch names, gh graphql reads

- `kr merge` and `kr ship` now send the fork and upstream URLs of `--repo` in the job's remote list, so the runtime gives the push a token even when that repository is not a remote of the current clone.
- `kr fetch` refuses Windows-reserved characters and 8.3 short names only on Windows. Names such as `a:b.py` extract on Linux and macOS. `.git` members are refused everywhere.
- The guard allows `gh api graphql -f query=...` when the query is not a mutation. Other `gh api` calls with fields still need `-X GET`, and the block message says so.
- `kiro/guard/test-guard.sh` defines `cc_case` and `cc_json` before first use, so the Claude tool cases run.
