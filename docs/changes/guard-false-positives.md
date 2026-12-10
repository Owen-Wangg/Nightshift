### Fixed (guard false positives)
- `uvx --from shellcheck-py shellcheck kiro/run.sh` (and `uvx shfmt`) is treated as a linter run: the files after the linter are read, not executed.
- A committed script that only tests or prints a `/proc/*/environ` path (`[ -r ... ]`, `test`, `echo`, `printf`) is no longer blocked. A script that reads the file, or prints `$KIRO_API_KEY`, still is.
- A Python heredoc that edits files named by plain string literals is allowed when ~/.kiro or test paths appear only inside strings. Computed paths, subprocesses, dynamic code and protected target paths stay blocked.
- `python -c` or `node -e` code that dumps `os.environ`, `process.env` or names `KIRO_API_KEY` is blocked; reading one named variable is allowed.
