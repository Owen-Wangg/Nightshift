### Faster `ns merge` and `ns ship`

- `ns merge` and `ns ship` now send just the commit id when HEAD is clean and already pushed (as `ns exec` does), in one shell opened early, and fall back to the bundle otherwise. No bundle build or upload on the common path.
- `ns ship` tail: no extra `gh pr view` for a PR it just created, the fork's default branch and the branch fetch run while the PR merges, and main plus the branch deletes go in one `git push`.
- The merge test gate reuses a warm `uv` venv on the VM, keyed by the `uv.lock` hash (about 5.4 s saved per ship on a cold venv). Used only when the tree has exactly one `uv.lock` and `UV_PROJECT_ENVIRONMENT` is not set.
