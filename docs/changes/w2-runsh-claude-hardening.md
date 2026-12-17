### Claude jobs: budget cap, no project config, no Kiro key, redacted log

- `run.sh` starts Claude Code with `--setting-sources user`, `--strict-mcp-config`, `--max-budget-usd` (from `NS_CLAUDE_MAX_USD`, default 20; zero, empty-as-unlimited or non-numeric values are refused) and `--max-turns 200`. The prompt follows `--`. The repository `CLAUDE.md` is passed as framed project notes. Managed settings set `enableAllProjectMcpServers` to false.
- `KIRO_API_KEY` is never fetched for Claude jobs and, for Kiro jobs, only the `kiro-cli` process receives it.
- The Claude log filter redacts AWS access keys, GitHub tokens and the key values held in the environment.
- Model ids and region come from `NS_BEDROCK_PROFILE_PREFIX` (default `us`) and `NS_BEDROCK_REGION` (default `ca-central-1`).
- A termination signal during startup now still removes the temporary directory.
