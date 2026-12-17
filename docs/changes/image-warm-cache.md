### Changed (agent image)
- The image installs Python 3.12 and 3.10 and warms uv's cache (`UV_CACHE_DIR=/home/agent/.cache/uv`) with ns's locked dependencies, dev group included (pytest-xdist among them), so `uv sync` in a fresh clone links from the cache.
- The lock files come from `kiro/ns-lock/` if present, else from the repository at build time (`NS_LOCK_REPO`, `NS_LOCK_REF`); without them the warm-up is skipped with a warning.
