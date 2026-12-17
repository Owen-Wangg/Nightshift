### Clearer error messages

- Offline: ns gives up within about 15 seconds with "AWS could not be reached ... check your network or VPN".
- Expired or missing AWS login names the profile and gives the exact `aws sso login` command.
- `ns doctor` and `ns keys` say which key failed (Kiro API key or GitHub token), why, and the `ns keys` command to replace it.
- Every failing `ns doctor` check now ends with one concrete command.
