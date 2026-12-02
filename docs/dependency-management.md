# Dependency Management

| Component | Declared in | Locked in | Notes |
| --- | --- | --- | --- |
| `kr` client (Python 3.10+) | `kr/pyproject.toml` (`boto3`, `botocore[crt]`, `bedrock-agentcore`; `pytest` as a dev group) | `kr/uv.lock` | Install and test with `uv run --with pytest pytest -q` from `kr/`. |
| `kr-remote` on the runtime (Python 3.9) | `kiro/Dockerfile` | `boto3==1.42.97` in a dedicated virtual environment at `/opt/kr` | Python 3.9 is the system Python of Amazon Linux 2023. |
| Image tools | `kiro/Dockerfile` `ARG`s: `NODE_VERSION`, `UV_VERSION`, `PLAYWRIGHT_CLI_VERSION`, `TYPESCRIPT_VERSION`, `TS_NODE_VERSION`, `KIRO_CLI_VERSION`, `SYSTEM_BOTO3_VERSION`, `AWSCURL_VERSION` | the same `ARG`s | Node and uv downloads are verified by SHA-256; the Kiro CLI installer verifies its own package. |

## Updating

- **Client:** change the range in `kr/pyproject.toml`, run `uv lock --upgrade-package <name>`, run the tests, and commit `uv.lock`.
- **Image tools:** change the `ARG`, then run `kr admin build-image` and `kr upgrade`. Find current versions with `npm view typescript version`, `npm view ts-node version`, `pip index versions awscurl`, and the [Kiro CLI releases](https://kiro.dev).
- Rebuild the image after any change under `kiro/`; running sessions keep the image they started with.
