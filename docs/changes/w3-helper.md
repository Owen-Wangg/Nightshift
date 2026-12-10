### Job repository list is locked, and the helper accepts LFS and wiki paths

`write_job_repos` in `run.sh` now takes the same `repos.lock` as kr-remote, creates the directory when it is missing, and fails the job (exit 4) with a clear error when a job repository cannot be registered. The credential helper accepts `owner/repo.git/info/lfs` and `owner/repo.wiki(.git)`, and clamps `KR_TV_RETRY_BASE` to under two seconds. Left for the guard owner: add `/run/kr-job` to `SELF_ROOTS` (F-16).
