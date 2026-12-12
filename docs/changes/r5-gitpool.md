### Windows symlinks, Ctrl+C-safe joins, top-up log

- `kr exec` no longer uploads a Windows symlink with an absolute target (`\\?\C:\...`, drive or UNC path): it would dangle on the VM, so the link is skipped and listed like other skipped files. The `\\?\` prefix is stripped from relative targets.
- The git probe, snapshot cleanup, pool claim keep-alive and pool warm-up now join threads in 0.2 s slices, so Ctrl+C works on Windows while they run.
- The pool top-up log is moved aside to `pool-topup.log.old` when it is over 1 MB and cannot be emptied (held by the previous child or an editor), instead of growing without limit.
