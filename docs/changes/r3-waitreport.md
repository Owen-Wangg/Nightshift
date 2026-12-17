### Fixed (ns wait --report)
- The report names the branch the job pushed: only lines under a push `To <url>` header count, so a later `git fetch` (`-> upstream/main`) no longer wins.
- A job whose `output-final.log` is still syncing stays unreported (retried each poll, up to 60 s after its exit code) instead of printing "(output-final.log not found)" once and never again.
- Report lines have ANSI/terminal escape sequences and control characters removed, and are split on newlines only.
