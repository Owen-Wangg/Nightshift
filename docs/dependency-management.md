# Dependency Management

| Component | Declared in | Locked in | Notes |
| --- | --- | --- | --- |
| `kr` client (Python 3.10+) | `kr/pyproject.toml` (`boto3`, `botocore[crt]`, `bedrock-agentcore`; `pytest`, `pytest-xdist`, `pytest-cov` and `ruff` as a dev group, the last two pinned) | `kr/uv.lock` | Install with `uv sync --frozen`, test with `uv run pytest -q` from `kr/` (parallel by default; `-n0` runs one process). |
| `kr-remote` on the runtime (Python 3.9) | `kiro/Dockerfile` | `boto3==${SYSTEM_BOTO3_VERSION}` (`1.42.97`, one `ARG` shared with the system install) in a dedicated virtual environment at `/opt/kr` | Python 3.9 is the system Python of Amazon Linux 2023. |
| Image tools | `kiro/Dockerfile` `ARG`s: `NODE_VERSION`, `AWS_CDK_VERSION`, `UV_VERSION`, `PLAYWRIGHT_CLI_VERSION`, `TYPESCRIPT_VERSION`, `TS_NODE_VERSION`, `KIRO_CLI_VERSION`, `CLAUDE_CODE_VERSION`, `SYSTEM_BOTO3_VERSION`, `AWSCURL_VERSION` | the same `ARG`s | Node and uv downloads are verified by SHA-256; the Kiro CLI installer checks its package against the vendor's release manifest (no fixed hash or signature is published). |

Pinned image versions, from the `ARG`s in `kiro/Dockerfile` (`kr/tests/test_docs.py` checks that this table matches):

| Tool | Version | Source |
| --- | --- | --- |
| Node.js | 24.23.0 LTS | `NODE_VERSION`, SHA-256 pinned in `NODE_SHA256` |
| TypeScript | 5.9.3 | `TYPESCRIPT_VERSION` |
| ts-node | 10.9.2 | `TS_NODE_VERSION` |
| AWS CDK CLI | 2.1149.0 | `AWS_CDK_VERSION` |
| uv | 0.13.12 | `UV_VERSION`, SHA-256 pinned in `UV_SHA256` |
| Playwright CLI | 0.1.25 | `PLAYWRIGHT_CLI_VERSION` |
| Kiro CLI | 3.8.1 | `KIRO_CLI_VERSION`, the installer checks the package against the vendor's release manifest (no fixed hash or signature is published) |
| Claude Code | 2.1.341 | `CLAUDE_CODE_VERSION`, SHA-256 pinned in `CLAUDE_CODE_SHA256` (native linux-arm64 binary) |
| boto3 (system Python and `/opt/kr`) | 1.42.97 | `SYSTEM_BOTO3_VERSION` |
| awscurl | 0.45 | `AWSCURL_VERSION` |
| AWS CLI v2 | Amazon Linux 2023 `awscli-2` package | `dnf`, so it moves with the base image |
| Python | 3.12, preinstalled with uv | other versions download on demand |

## Updating

- **Client:** change the range in `kr/pyproject.toml`, run `uv lock --upgrade-package <name>`, run the tests, and commit `uv.lock`.
- **Image tools:** change the `ARG`, then run `kr admin build-image` and `kr upgrade`. Find current versions with `npm view typescript version`, `npm view ts-node version`, `pip index versions awscurl`, and the [Kiro CLI releases](https://kiro.dev).
- **Node.js:** stay on an LTS line. Change `NODE_VERSION` and `NODE_SHA256` together (the arm64 `.tar.xz` line of that release's `SHASUMS256.txt`), then rebuild. The same applies to `UV_VERSION` and `UV_SHA256`.
- **Claude Code:** change `CLAUDE_CODE_VERSION` and `CLAUDE_CODE_SHA256` together. Take the new SHA-256 from `https://downloads.claude.ai/claude-code-releases/<VERSION>/manifest.json` (`platforms.linux-arm64.checksum`), not from a file you downloaded yourself, then rebuild with `kr admin build-image`. The build checks the hash, that the file is an arm64 ELF binary, and that `claude --version` prints the new version. Then run `kr upgrade` and `kr doctor`, which shows the installed version. The Bedrock model ids (`us.anthropic.claude-sonnet-5-5` and the other two) are pinned in `kiro/run.sh`, `kr/src/kiro_remote/config.py` and `developer.yaml`, not in the Dockerfile; a Claude Code bump does not change them.
- **AWS CDK:** `npm view aws-cdk version`, then change `AWS_CDK_VERSION` in `kiro/Dockerfile`.
- **AWS CLI:** it comes from the AL2023 package, so a rebuild picks up the latest package. Check with `dnf info awscli-2` on Amazon Linux 2023.
- **Python 3.12:** change the `uv python install 3.12` line in `kiro/Dockerfile`.
- **Drift check:** `.github/workflows/version-drift.yml` runs weekly (and on manual dispatch). It compares every image `ARG` pin above (Node.js within its major line) with the latest release on nodejs.org, npm, PyPI and the Kiro CLI download site. When something is behind, it opens or updates one issue titled "Image tool versions are behind the latest releases", and closes it when nothing is. It uses only the automatic `GITHUB_TOKEN` (`contents: read`, `issues: write`). Lint workflow changes with [actionlint](https://github.com/rhysd/actionlint).
- Rebuild the image after any change under `kiro/`; running sessions keep the image they started with.
- **Dependabot:** `.github/dependabot.yml` covers the `kr` lockfile and the GitHub Actions versions. For the `docker` ecosystem it can only see the base-image digest, because the tool versions are `ARG` pins in the Dockerfile; the weekly drift check above covers those.
