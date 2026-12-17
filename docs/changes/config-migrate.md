### Added (ns migrate)
- `ns migrate` (also `ns migrate`) copies the settings folder `~/.kiro-remote` to the new `~/.nightshift`: dry run by default, `--apply` copies, a second run changes nothing, and it never deletes anything or calls AWS.
- The settings folder is now `NS_CONFIG_DIR`, else `~/.nightshift` if it exists, else `~/.kiro-remote` if it exists, else `~/.nightshift`.
- `ns doctor` prints which settings folder is in use and how to migrate from the legacy one.
