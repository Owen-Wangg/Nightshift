### kr merge reads a result streamed during the import

- With the one-shell exec-run path the merge job's whole output can arrive while the import call runs. kr merge now captures stdout from before the import, so kr ship no longer stops with 'No KR_MERGE_RESULT line' after a passing merge.
