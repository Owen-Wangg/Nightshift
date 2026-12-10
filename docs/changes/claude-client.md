### kr engine: choose Kiro or Claude Code

- `kr run`, `kr fan` and `kr resume` take `--engine kiro|claude`. `kr resume` uses the engine of the job it continues and refuses a different one.
- `kr engine` shows the default engine and where it comes from. `kr engine claude` or `kr engine kiro` saves it in `~/.kiro-remote/config.json`. `KR_ENGINE` overrides the saved default, and `--engine` overrides both.
- With the claude engine, `--model` accepts `sonnet`, `haiku`, `opus` or the three full model ids and rejects anything else before a job starts.
- `spec.json` gets `"engine": "claude"` only for claude jobs. `kr status` shows it in the MODE column, for example `run/claude`.
- When a Kiro job ends with an error that mentions credits, quota or a usage limit, `kr run` and `kr resume` print `Out of Kiro credits? Switch with: kr engine claude` on stderr.
