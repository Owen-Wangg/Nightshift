### Stack: Bedrock Region and prefix, job cap, alarm defaults

- New developer stack parameters `BedrockRegion` (default `ca-central-1`), `BedrockProfilePrefix` (default `us`) and `JobMaxUsd` (default 20), passed to the runtime as `NS_BEDROCK_REGION`, `NS_BEDROCK_PROFILE_PREFIX` and `NS_CLAUDE_MAX_USD`. Existing stacks keep today's behaviour.
- Claude model access uses `foundation-model/anthropic.claude-*` in any Region, only through the three pinned inference profiles (`bedrock:InferenceProfileArn`); `global.*` profiles stay denied.
- Cost alarms: hourly default 12 GB-hours (`>=`, missing data kept visible), daily default 128. New stacks only; `ns upgrade` keeps existing values. A second monthly budget filtered on Amazon Bedrock is created with the tag-filtered one.
