### Changed (kr onboard, kr upgrade, kr doctor)
- `kr onboard` checks the Region against the supported list before any prompt, and says what to do when the shared base stack is missing (`kr admin deploy-base`, then `kr admin build-image`, otherwise ask your lead).
- `kr onboard` asks for a monthly budget (suggested 100 USD) and an alert email, and never resets an existing budget. `kr onboard` and `kr upgrade` keep the `BedrockRegion`, `BedrockProfilePrefix` and `JobMaxUsd` stack parameters.
- `kr onboard` asks for `--name` when the AWS identity is a `botocore-session-*` name, an `i-*` instance id or the root user, because those names change between logins.
- A GitHub network error or timeout is one clear line; only HTTP 401 means the token was rejected.
- `kr doctor` fails with `kr onboard` as the fix when the developer stack is missing, shows an info row when `MonthlyBudgetUsd` is 0, shows the `claude --version` error instead of "not installed", and gives different advice for access denied, throttling, a missing model and network errors. It names the stack's Bedrock Region and profile prefix.
