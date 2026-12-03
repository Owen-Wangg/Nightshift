# Contributing

This repository has two parts: `kr/` (the command-line client, Python 3.10+, managed with uv) and `kiro/` (the agent image: Dockerfile, shell scripts and a Python 3.9 job runner). Docs are in `docs/`.

## Set up

```bash
cd kr
uv sync --frozen
```

You do not need Docker, Node.js or CDK to work on `kr`. The agent image is built on CodeBuild by `kr admin build-image`.

## Check your change

Run these from `kr/` before every commit. CI runs the same checks.

```bash
uv sync --frozen
uvx ruff check .
uv run --frozen pytest -q
```

CI also runs cfn-lint and Checkov on the templates, Bandit and Semgrep, `pip-audit`, gitleaks, and an image job (ShellCheck, Hadolint, a build and a Trivy scan). See [.github/workflows/ci.yml](.github/workflows/ci.yml).

## Code style

- Line length is 120 (ruff, configured in `kr/pyproject.toml`). Follow the style of the file you edit.
- `kiro/kr-remote` runs in the microVM on the system Python 3.9, so keep it compatible.
- Pin versions and commit lock files. See [Dependency Management](docs/dependency-management.md).
- Never put keys or tokens in code, tests, logs or docs.
- Keep the CloudFormation templates least-privilege, and explain any new IAM permission in your pull request.

## Docs

`kr/tests/test_docs.py` fails when docs and code disagree:

- relative markdown links in the README and `docs/` must resolve;
- every path in the README `Directories` tree must exist;
- every `kr` command in `kr --help` must appear in `docs/user-guide.md`, and every `kr` command used there must exist.

When you add or change a command, a template parameter or a file, update the matching guide and add a line under `Unreleased` in [docs/changelog.md](docs/changelog.md). Do not state in a guide something the code does not do. The [Security Guide](docs/security-guide.md) separates "Implemented" from "Recommended" on purpose.

## Commits and pull requests

- Work on a branch, not on `main`.
- Use [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<scope>): <Subject>`, with types `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `chore` and `ci`. Use the imperative mood, a capitalized subject of at most 50 characters and no trailing period. Wrap the body at 72 characters and reference issues as `Refs #N`.
- In the pull request, say what changed, why, and how you tested it.

## Security problems

Do not post keys, tokens or exploit details in a public issue. For a leak in a deployed account, follow the [incident runbook](docs/security-guide.md#incident-runbook).
