# Why the first `kr exec` on a new session is slow

Reported: about 21 s cold, about 5 s warm (image build-60, Windows laptop). Cold means the first job on a freshly started microVM.

## What was and was not measured

I had no AgentCore session in this job, so the VM-side cold numbers are **not measured**. What I could measure is the CPU part on a warm local disk (aarch64 microVM, Python 3.12, `/opt/kr/bin/python`). The cold-only part is lazy disk loading, which a warm local disk hides. Read the table as "what each step costs even when every file is cached" plus a list of the files each step loads for the first time. To get the real split, read the `[kr] timing:` line and `phases` in `result.json` of a cold and a warm job (`kr logs`, `kr result`); the steps below map to `prepare` (cache, worktree) and `boot` (run.sh).

## Where the first exec job spends time (VM side)

| Step (code) | CPU cost warm, measured | First-use cost cold (files loaded) |
|---|---|---|
| `/opt/kr/bin/python kr-remote exec-run` start, `import boto3` | 0.20 s | python, boto3, botocore, urllib3 (hundreds of small files) |
| `boto3.client("s3")` in `s3_client()` | +0.16 s | botocore `s3/service-2.json`, endpoint rules, partitions. The old warm-up only ran `import boto3`, so this was never pre-read |
| `ensure_cache`: `mkdir /home/agent/repos`, `git init --bare`, `remote`, `config` | about 0.01 s | git binary (already warmed), new directory on the lazily loaded disk |
| `git bundle verify`, `git fetch <bundle>`, `rev-parse`, `update-ref` | under 0.05 s | `git-index-pack`, `git-fetch-pack`, bundle code paths. Not touched by the old warm-up (it only did init, commit, worktree add) |
| `prepare` exec branch: `checkout --force`, `clean -ffdxq`, first `worktree add` | under 0.05 s | `/home/agent/work` creation, checkout and clean paths |
| `/mnt/s3files/jobs/<id>` writes (spec, state, heartbeat) | not measurable here | first access to the network mount |
| `git fetch https://github.com/...` (commit path only) | network | `git-remote-https`, libcurl, libssl, then the credential helper: bash plus `/opt/kr/bin/python` with `boto3.client("bedrock-agentcore")`, which loads another service model |

The CPU numbers are small, so the 16 s gap is almost all disk reads of first-used files plus the first network round trips (Token Vault token, GitHub). The old warm-up already covered claude, git init/commit/worktree, `import boto3`, `kr-remote status`, python 3.12/3.10 under uv, tmux, node and kiro-cli.

## What was missing from the warm-up

1. The S3 client and the `bedrock-agentcore` client were never built, so botocore's service models and endpoint data stayed cold. Both are needed by every exec job (bundle download, heartbeat, final puts; token fetch for any GitHub fetch).
2. The bundle path (`bundle verify`, `fetch <bundle>`, `update-ref`, `checkout`, `clean`) and `git init --bare` ran for the first time in the job.
3. `/home/agent/repos` and `/home/agent/work` were created by the job; `/mnt/s3files/jobs` was first touched by the job.
4. The https transport files (`git-remote-https`, `git-http-fetch`) were first read when the first fetch started.

## Change

`kiro/warmup.py` gets three steps after `job-start`, each inside the existing 90 s budget and each failing soft:

- `cold-dirs`: creates the repo cache and work folders, and reads one entry of the jobs folder.
- `cold-boto`: one Python start that builds the S3 and `bedrock-agentcore` clients (no credentials needed, no network) and imports `urllib3`, `tarfile`, `zlib`, `ThreadPoolExecutor`.
- `cold-git`: on a throwaway repo in a temp dir, runs the exec-job git calls (bare init, remote add, config, bundle create/verify/fetch, update-ref, worktree add, checkout, clean, worktree remove) and reads the https transport binaries without starting them.

Not done, on purpose: no real repository is cloned and no token is fetched (the repository and token are unknown at warm-up time), and no network call is made.

## Expected saving

Local warm cost of the new steps is 0.5 s in total, so they add about that much to the warm-up, which runs before the session takes traffic. The saving is the disk-load time of the files above, which I cannot size without a cold VM. My estimate (unverified) is 2 to 5 s of the 16 s gap: the two service models and the git bundle tools are the largest items not covered before. The rest of the gap is likely the first network round trips (Token Vault, GitHub, S3 mount) which warm-up cannot do. To verify: build the image, start a fresh session, run `kr exec` twice, compare `prepare` and `boot` in the `[kr] timing:` line with the build-60 numbers.
