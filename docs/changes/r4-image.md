### Faster image builds and a sturdier upgrade wait

- The CodeBuild image project turns on a local Docker layer cache and BuildKit, so a rebuild after a change to
  `run.sh` or `ns-remote` reuses the earlier layers. Run `ns admin deploy-base` once to pick it up (estimate: about
  3 minutes saved per rebuild; not measured).
- The two `uv sync` cache warm-ups in the Dockerfile now run in parallel, and a failure of either still fails the build.
- `ns admin build-image` prints the seconds per CodeBuild phase instead of the fixed "4 to 5 minutes" claim.
- Waits poll every 5 s after 30 s (was 10 s after 60 s), so completion shows up sooner. This also applies to
  the stack wait; its test is updated.
- `ns upgrade` compares the runtime image by repository and tag, and accepts READY with a changed update time after
  20 s, so a differently spelled URI no longer costs 60 s and a false warning.
