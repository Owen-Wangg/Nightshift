### One secret filter for `kr exec` and the safety branch

- The `kr exec` snapshot filter and the `kr-remote` safety-branch filter now use the same file names and token patterns. New names: `.npmrc`, `.pypirc`, `.git-credentials`, `.netrc`, `kubeconfig`, `.dev.vars`, `*.tfstate`, `*.tfvars`, `.my.cnf`, `*.kdbx`, `id_*` private keys. New token patterns: Slack `xoxb-`/`xoxp-`, Stripe `sk_live_`, Google `AIza`, GitLab `glpat-`. The safety branch now also skips files inside `.aws/`, `.ssh/`, `.gnupg/`, `.kube/` and `.azure/` and files whose content holds a token. `credentials*` no longer hides source files such as `credentials.ts`.
- `kr exec` scans modified tracked files for tokens and prints a warning. It still sends them, because dropping a tracked file would delete it on the runtime.
- The Git credential helper drops a trailing newline from the Token Vault token and refuses a token with other control characters or spaces. Its error never contains the token.
- Not changed here: `KR_GITHUB_TOKEN` with a trailing newline can still be printed by `kr keys` (`provisioning.py`, `cli.py`), outside the files this change may edit.
