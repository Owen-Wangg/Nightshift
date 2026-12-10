### kr flow: fix rounds respect the job limit, engine flags, rerun advice

- `kr flow` starts a fix round only when its fix jobs, their tests, review, integrate and final test still fit under `--max-jobs`. Otherwise it stops as unresolved and says so, instead of spending jobs and stopping at the job cap.
- New `kr flow --engine`, `--model` and `--protect-tests`; `--engine` replaces the manifest's top-level `engine`.
- After an interrupted or stopped flow, kr says how to run it again (new branch names, or delete the pushed branches) and which jobs may still run. `docs/flow.md` documents the job count formula (`2 x tasks + 3`).
