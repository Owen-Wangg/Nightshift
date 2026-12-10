### GitHub token only for the job repository

git now sends the repository path to the credential helper (`credential.useHttpPath`), and the helper answers only for the job's origin and upstream repositories (taken from the workspace remotes by `run.sh` before the agent starts). Other repositories get no token. The helper also retries Token Vault lookups that fail with `NoCredentialsError` or a connection or throttling error, with jitter, before it gives up.
