### kr ship: atomic main push, locale-proof

- The `main` push of `kr ship` is `--atomic` again: when the fork refuses `main` (protected branch, hook, non fast-forward), no merged branch is deleted on the fork any more.
- When the push fails because a branch is already gone (the fork auto-deleted it), `kr ship` asks the fork which names are left and retries once without the gone ones, so `main` is never held back.
- Pushes run with `LC_ALL=C LANGUAGE=C`, so the "does not exist" check also works with German, French or Japanese git (no false "ship failed" after a landed push).
