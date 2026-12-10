### Narrower Claude model grant and opt-in Bedrock budget

The runtime role may now call only the three named Claude foundation models (any Region), still only
through the pinned inference profiles. The account-wide Bedrock budget is now opt-in with
`BedrockBudgetUsd` (default 0) and also counts the per-model "Claude ... (Amazon Bedrock Edition)"
services where Claude usage is billed. Changed alarm defaults apply to new stacks only; existing
stacks keep their value until you pass the parameter.
