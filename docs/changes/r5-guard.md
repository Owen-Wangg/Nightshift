### Guard: variable arguments after test tools, private event file

- `uv run pytest -q $F` (and ruff, mypy, ...) is no longer blocked as "command built by expansion"; `uv run $CMD`, `uvx $F`, `npx $F x` and a variable after any other command still block.
- `run-guard.sh` sets `umask 077`, so the hook event copy (tool input) is owner-only.
