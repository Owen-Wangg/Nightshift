### ns exec: the git probe is one parallel round

The dirty-tree probe now runs `git status`, `for-each-ref --contains HEAD`, `git diff --binary HEAD` and
`config core.autocrlf` together instead of in three steps, so it costs one git process time (0.3 to 0.5 s on
Windows) instead of three. The result and error messages are unchanged.
