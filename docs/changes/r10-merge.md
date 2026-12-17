### Merge: a `--test` command can no longer change what is pushed

`ns-merge` pushes the sha it recorded before the tests ran. If the test command moves HEAD (for example by committing), nothing is pushed, the result has `status=error` and `test_head`, and the error names both shas.
