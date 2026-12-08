### Fixed (image)
- The image's uv cache warm-up now also caches kr's build backend (the `build-system.requires` of `kr/pyproject.toml`, including the editable-install requirements) for Python 3.12 and 3.10, so `uv sync --locked --offline` in a fresh clone no longer fails with "Failed to resolve requirements from build-system.requires".
