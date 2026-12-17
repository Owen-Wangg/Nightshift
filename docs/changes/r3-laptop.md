### Laptop side: ship push, Ctrl+C, CRLF patches, capped diff

- `ns ship` first pushed main and the branch deletes with `git push --atomic`. Round 4 removed `--atomic` (a branch the fork had already deleted made the whole push fail and held main back); round 5 restored it and retries once without branches that are already gone.
- Ctrl+C in `ns ship` (pre-flight, checks, `parallel_map` reads) answers within 0.2 s; the wake runs on a daemon thread and is not joined on interrupt.
- `ns exec` sends a patch only when `git add` would not change the untracked files: a text file with `\r` goes through the bundle when `.gitattributes` sets `text` or `eol` for it. Symlink targets use `/`.
- `probe` reads `git diff --binary` in chunks and kills that git child past 32 MiB (200 MB binary change: probe 42.4 s to 19.8 s here; the rest is `git status`).
- `_find_toplevel` does not `resolve()` on Windows, so `subst` and mapped drives match git's spelling.
