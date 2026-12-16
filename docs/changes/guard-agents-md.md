### Changed (guard)
- The guard now blocks writes to `AGENTS.md` and `AGENTS.override.md` in any directory, exactly like `CLAUDE.md` and `CLAUDE.local.md`: file tools, shell redirects, `sed -i`, `cp`, `mv`, `tee`, `truncate`, `rm`, `ln`, and python and node one-liners and heredocs. A job cannot plant instructions that later jobs read as project notes.
- Reading stays allowed (`cat`, `grep`, `rg`, `head`, `git diff`, `git show`, `git log`), and so do unrelated names such as `README.md` or `MY_AGENTS.md.txt`.
