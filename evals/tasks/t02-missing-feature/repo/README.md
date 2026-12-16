# wordstat

Counts lines and words of a text file.

    python wordstat.py FILE
    lines: 3
    words: 12

With `--json` it prints one JSON object with integer fields `lines` and `words`, for example
`{"lines": 3, "words": 12}`, and nothing else on standard output.

A file that cannot be read prints `wordstat: cannot read FILE` to standard error and exits with status 2.
Success exits with status 0. `main(argv)` returns the exit status instead of calling `sys.exit`.
