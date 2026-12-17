### Fixed (ns doctor)
- `ns doctor` reads the GitHub token from Token Vault directly. It asked the credential helper without a repository path, which the scoped helper (useHttpPath) now refuses, so build-52 reported the token as missing.
