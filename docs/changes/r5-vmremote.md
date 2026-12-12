### VM runner: patch import hardening, crash marker

- `-n auto` no longer runs on half the workers for 15 minutes after a job crashes: a stopped job's marker counts for 60 s only.
- A patch upload over 512 MB, with duplicate members, or with a deeply nested manifest gets `invalid-patch` and the client falls back to a bundle, instead of a traceback.
- A patch that adds a gitlink (mode 160000) or touches `.gitmodules` or any case variant of `.git` is refused.
