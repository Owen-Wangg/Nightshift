### Ship and merge correctness fixes (r4)
- `kr ship` no longer fails after a good merge on repos that delete head branches on merge: the main push is not `--atomic`, and a branch the fork already deleted counts as deleted.
- Ctrl+C during the streamed import of `kr merge` / `kr ship` now stops watching (exit 130) instead of silently reattaching.
- The merge job's stale-editable cleanup removes only the exact project's `.pth` and finder files, not another project whose name contains it.
- Untracked symlink targets keep a backslash on Linux and macOS; only Windows rewrites it to `/`.
- `gitlocal.clear_caches()` also clears the probe cache.
