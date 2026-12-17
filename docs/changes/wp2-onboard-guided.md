### Guided, retry-safe `ns onboard`

- `ns onboard` prints the plan (account, Region, name, engines) and asks before it creates anything; `--yes` skips the question.
- A rejected GitHub token is asked for again (3 tries) and the error names the right retry command. The runtime is deployed first and the keys are stored last, so a failed deploy leaves nothing half done.
- The saved profile is the one actually used. A missing profile lists the profiles you have, the login hint depends on SSO or access keys, and `AccessDenied` names the role and who to ask.
- A bad budget or email is asked for again, the alert email defaults to `git config user.email`, and the end of onboarding lists three next steps and reminds you to confirm the SNS subscription.
- New `--bedrock-budget` on `onboard` and `upgrade`; every template parameter is now kept on a re-onboard or upgrade (the Bedrock budget was reset before).
- `ns admin deploy-base` activates the `Owner` and `Project` cost allocation tags, or prints the console step.
- Help text, errors and the epilog say `ns`; `ns` with no setup says "First time? Run `ns onboard`".
