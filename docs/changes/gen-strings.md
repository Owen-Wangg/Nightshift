### Changed (engine-neutral text)
- Help, messages and docstrings no longer assume Kiro: `--model` explains both engines (claude: sonnet, haiku or opus; kiro: a Kiro model id), `ns keys` says the Kiro key is optional, and cost messages say Kiro credits for kiro and Bedrock usage billed to the AWS account for claude.
- `ns flow` and `ns shard` print the "continue on the other engine" hint for each failed job whose engine was unavailable. They never prompt and never switch engines.
- `ns office` shows each job's engine and notes when the engine was unavailable.
