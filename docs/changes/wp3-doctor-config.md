### `ns doctor` before onboarding, and config fixes

- `ns doctor` works before `ns onboard`: it checks git, the AWS CLI, the AWS login, the Region and the shared base stack, and ends with `Next: ns onboard` (or the lead steps when the base stack is missing).
- After onboarding, `ns doctor` ends with a `Next: ns exec ...` line, or repeats the first failing fix.
- Claude failure advice names the console path (Bedrock > Model access) and mentions Kiro only when Kiro is set up.
- `ns doctor` warns when the `Owner` cost allocation tag is inactive or the cost alarm email is not confirmed.
- Hints in `config.py` and `doctor.py` say `ns`; the engine list is `claude`, `kiro`.
- An empty `~/.nightshift` no longer hides a legacy `~/.kiro-remote/config.json`; a stale lock file is taken over after 5 seconds.
