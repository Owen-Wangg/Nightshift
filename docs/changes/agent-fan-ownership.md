### kr fan file ownership

- A `kr fan` line can start with `[files: a, b]` (after an optional `<role>:`) to declare the files or folders its prompt may edit.
- Lines with a declaration get a sentence telling the agent to edit only those paths. Lines without one are unchanged.
- Before any job starts, `kr fan` refuses overlapping declarations (same rule as `kr flow`) and lists each overlapping pair. `--allow-overlap` starts the jobs anyway.
