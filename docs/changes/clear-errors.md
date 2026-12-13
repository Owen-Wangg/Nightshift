### Clearer error messages

- Offline: kr gives up within about 15 seconds with "AWS could not be reached ... check your network or VPN".
- Expired or missing AWS login names the profile and gives the exact `aws sso login` command.
- `kr doctor` and `kr keys` say which key failed (Kiro API key or GitHub token), why, and the `kr keys` command to replace it.
- Every failing `kr doctor` check now ends with one concrete command.
