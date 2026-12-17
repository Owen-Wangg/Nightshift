### Image warm-up uses the lock files of the commit being built

`ns admin build-image` now adds `ns/pyproject.toml` and `ns/uv.lock` to the build zip as `ns-lock/`, and `kiro/.dockerignore` lets them into the context. The Dockerfile no longer downloads them from `main`. It runs `uv sync --locked --no-install-project` for Python 3.12 and 3.10, and fails with a clear message when the files are missing, unless built with `--build-arg NS_LOCK_REQUIRED=0`. `kiro/ns-lock/` is git-ignored. CI must create it before `docker build`.
