### Fixed (image)
- The image drops the bundled pip of the uv-managed Python 3.10, whose vendored certifi failed the Trivy CRITICAL gate. uv virtual environments do not use it.
