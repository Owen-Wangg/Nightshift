### `ns fetch` and `ns logs` fixes

- `ns fetch` and `ns exec --fetch` refuse an archive that holds any member inside a `.git` folder (or a link to one), so a runtime cannot plant a hook or config in your repository. Absolute paths, `..`, links out of the target and device files were already refused, on every Python version.
- `ns logs` of a job that has just ended reads `output-final.log` from S3 first, so it no longer prints a stale copy of `output.log`. It falls back to `output.log`, and says on stderr when `output-final.log` is a capped tail.
