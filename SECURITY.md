# Security policy

## Reporting a vulnerability

Please do not open a public issue with exploit details, keys or tokens.

1. Use GitHub's private vulnerability reporting: open the **Security** tab of this repository and choose **Report a vulnerability**, if the button is shown.
2. If it is not shown, open a public issue that says only that you have a security report and asks for a private contact. Leave out the details.

This is a small, maintained-on-a-best-effort-basis project. There is no promised response time and no bug bounty.

## What is in scope

The code in this repository: the `ns` client (`ns/`), the agent image and guard (`kiro/`) and the CloudFormation templates. What is enforced and what is only recommended is listed in the [Security Guide](docs/security-guide.md).

## If a credential leaked in a deployed account

Follow the [incident runbook](docs/security-guide.md#incident-runbook). Rotating the key comes first; a report can wait.
