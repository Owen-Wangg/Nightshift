### Changed (ns onboard, ns upgrade, ns doctor)
- `ns onboard` checks the Region against the supported list before any prompt, and says what to do when the shared base stack is missing (`ns admin deploy-base`, then `ns admin build-image`, otherwise ask your lead).
- `ns onboard` asks for a monthly budget (suggested 100 USD) and an alert email, and never resets an existing budget. `ns onboard` and `ns upgrade` keep the `BedrockRegion`, `BedrockProfilePrefix` and `JobMaxUsd` stack parameters.
- `ns onboard` asks for `--name` when the AWS identity is a `botocore-session-*` name, an `i-*` instance id or the root user, because those names change between logins.
- A GitHub network error or timeout is one clear line; only HTTP 401 means the token was rejected.
- `ns doctor` fails with `ns onboard` as the fix when the developer stack is missing, shows an info row when `MonthlyBudgetUsd` is 0, shows the `claude --version` error instead of "not installed", and gives different advice for access denied, throttling, a missing model and network errors. It names the stack's Bedrock Region and profile prefix.
