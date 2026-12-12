### Changed (faster `kr logs` and `kr cancel` on finished jobs)
- `kr cancel` on a job whose exit code is already in S3 prints "had already finished" without opening a shell.
- `kr logs` reads the exit code, `output-final.log` and `output.log` in parallel. While the log is still settling it re-reads every 0.5 s (was 3 s) and stops as soon as two reads agree; the worst case is still 9 s.
