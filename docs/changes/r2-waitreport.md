### kr wait --report, kr fan --wait

- `kr wait --report [--tail N]` prints, as each job ends, its id, exit code, pushed branch, first summary line and the last N lines of its `output-final.log`.
- `kr fan --wait [--report]` waits for the jobs it started with the same output.
- `kr wait` polls faster: first checks after 0.5 s, capped at 3 s (was 3 s first, 12 s cap).
