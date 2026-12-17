### ns engine: choose Kiro or Claude Code

- `ns run`, `ns fan` and `ns resume` take `--engine kiro|claude`. `ns resume` uses the engine of the job it continues and refuses a different one.
- `ns engine` shows the default engine and where it comes from. `ns engine claude` or `ns engine kiro` saves it in `~/.kiro-remote/config.json`. `NS_ENGINE` overrides the saved default, and `--engine` overrides both.
- With the claude engine, `--model` accepts `sonnet`, `haiku`, `opus` or the three full model ids and rejects anything else before a job starts.
- `spec.json` gets `"engine": "claude"` only for claude jobs. `ns status` shows it in the MODE column, for example `run/claude`.
- When a Kiro job ends with an error that mentions credits, quota or a usage limit, `ns run` and `ns resume` print `Out of Kiro credits? Switch with: ns engine claude` on stderr.
