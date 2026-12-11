### Faster (kr exec)
- `kr exec` opens one shell to the runtime instead of three. The new `kr-remote exec-run` command imports the bundle, starts the job and streams the framed log in one process. `--bg` returns after the start. If the import is refused, the client tries the next bundle kind as before.
- A runtime image from before this change has no `exec-run`; `kr exec` detects that and uses the earlier `import-bundle`, `start` and `logs` shells. Output, exit codes and the recorded job are unchanged.
