# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No version has been released yet.

## Unreleased

### Added
- CI: Windows test job, coverage floor (50%), cfn-lint and Checkov on the templates, Bandit and Semgrep. Accepted findings are listed in the Security Guide.
- `kr/tests/test_docs.py`: fails when relative markdown links, `kr` commands in the user guide, or the README Directories tree drift from the repository.
- CI actions and the gitleaks image are pinned to commit SHAs and an image digest.
- GitHub Actions workflow (`.github/workflows/ci.yml`): ruff, pytest and `pip-audit` for `kr`, plus a gitleaks scan. Dependabot checks `kr`, the workflow actions and the image.
- MIT `LICENSE`, and the README license section now links to it.
- `infra.config.example` and `kiro/agent.config.example` (removed again below).
- Architecture diagram (`docs/media/architecture.drawio`) and network diagram (`docs/media/network-diagram.drawio`), drawn with the official AWS Architecture Icons, with PNG exports.
- `kr` client: `run`, `resume`, `exec`, `logs`, `status`, `fetch`, `attach`, `stop`, `sh`, `doctor`, `keys`, `onboard`, `upgrade`, `offboard`, and `admin deploy-base` / `build-image`.
- Checked, numbered log blocks (`kr-remote logs --framed`), so output lost when a connection drops is requested again.
- 8-hour job limit (`KR_JOB_TIMEOUT`), pruning of job folders older than 30 days, and `kr exec` running in the subfolder it was started from.
- Stack ownership tag (`KrIdentity`) and `kr onboard --takeover`.
- 30-day retention on the runtime log group, set by `kr onboard` and `kr upgrade`.
- Pinned versions of TypeScript, ts-node, Kiro CLI, boto3 and awscurl in the image.

### Changed
- `developer.yaml`: the shared S3 Files file system can be mounted only through the developer's own access point, and Token Vault secret patterns end in `-????????-??????`.
- `base.yaml`: the ECR repository keeps 100 images and expires untagged ones after 14 days.
- `kr offboard` reports failed steps and keeps local settings until everything has worked.

### Removed
- The legacy single-shared-runtime setup, which has been deleted from AWS: `kiro/deploy.py`, `kiro/connect.py`, `kiro/connect_win.py`, `kiro/cleanup.py`, `kiro/job.sh`, `kiro/setup-secrets.ps1`, `kiro/build-and-deploy.ps1`, `infra/cfn-vpc.yaml`, `infra.config.example` and `kiro/agent.config.example`.
- The `infra.config`, `kiro/agent.config` and `kiro/runtime_config.json` entries in `.gitignore`, the `job.sh` copy in the Dockerfile, and the legacy sections of the README and guides.

### Fixed
- User guide now lists `kr offboard`, `kr sh` and `kr admin`.
- Concurrent `kr` commands no longer lose job records; parallel `kr exec` runs in one repository no longer collide.
- Job output can no longer fake a job's exit status; large outputs no longer lose lines.
- Detached jobs no longer wait for a device-flow login; parallel jobs no longer overwrite each other's model setting.
