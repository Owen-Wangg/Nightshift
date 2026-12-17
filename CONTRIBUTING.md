# Contributing

ns runs coding agents (Claude Code on Amazon Bedrock by default, or Kiro) on Amazon Bedrock AgentCore. This repository has two parts: `kr/` (the command-line client, Python 3.10+, managed with uv) and `kiro/` (the agent image: Dockerfile, shell scripts and a Python 3.9 job runner). Docs are in `docs/`.

## Names

One project, several names, and none of them is changing: the command is `ns` (alias `night`; the old `kr` still works), the Python package is `nightshift` (in `kr/src/nightshift`), the directory `kr/` keeps its old name, and the repository is `Owen-Wangg/Kiro-AgentCore`. The image code in `kiro/` and some test and file names still say `kr`. This is history, not a second product.

## Set up

```bash
cd kr
uv sync --frozen
```

You do not need Docker, Node.js or CDK to work on `ns`. The agent image is built on CodeBuild by `ns admin build-image`.

## Check your change

Run these from `kr/` before every commit. `ruff`, `pytest-cov` and `pytest-xdist` are in the dev dependency group of `kr/pyproject.toml` (`ruff` and `pytest-cov` are pinned), so `uv run` uses the same versions everywhere.

```bash
uv sync --frozen
uv run ruff check .
uv run pytest -q --cov=nightshift --cov-report=term-missing:skip-covered
```

The coverage floor (`fail_under` in `kr/pyproject.toml`) applies to that last command. Tests run in parallel by default (`addopts = "-n auto"` in `kr/pyproject.toml`, about 40 to 75 s on 8 cores, the higher figure with coverage, instead of 200 s). Use `-n0` for one process, for example with a debugger or `-s`, and `-n 4` to set the worker count. Tests must not share temp paths, fixed ports or global state: use `tmp_path`, port 0 and `monkeypatch`.

The run ends with some skipped tests. The Chromium tests (`KR_BROWSER_TESTS=1`) and the Node based office tests skip unless you enable them; CI enables them in the image. You need them only when you change `kr/src/nightshift/office_static/` (see the [Modification Guide](docs/modification-guide.md)). A docs-only change needs `uv run pytest -n0 tests/test_docs.py`. If `KR_BUCKET` is set in your shell, run the tests with `env -u KR_BUCKET`.

To run every check below in parallel (about 70 s on an 8-core AgentCore microVM instead of about 290 s one after another; approximate), run `bash tools/check.sh` from the repository root. It runs pytest on the project's default Python and on 3.10 (the 3.10 run uses its own virtualenv `kr/.venv-py310` (created by `tools/check.sh`, not in git)), ruff, cfn-lint, Bandit, `test-guard.sh` and ShellCheck, prints one line per step with its seconds and pass or fail, shows the tail of each failed step (full output in the temporary directory it prints) and exits non-zero if any step failed. By default, when two or more of the default pytest run, the 3.10 pytest run and the guard test run, each gets about `CORES * 5 / 8` workers (5 / 5 / 5 on 8 cores, since they spend much of their time waiting on subprocesses), and a lone one gets all cores; set `KR_CHECK_NDEFAULT`, `KR_CHECK_N310` and `KR_GUARD_TEST_JOBS` to change the worker counts, and `KR_CHECK_ALL=1` (or `--all`, or `CI=true`) to run every step in full. The default and 3.10 pytest runs take about equally long and are the longest steps. A diff in which every changed path is under `docs/` or ends in `.md` skips the default pytest step (the skip is listed in the output), even though some tests read `README.md`, `docs/*.md` and `kiro/steering/*.md`. When you change those files, run the matching tests yourself (for example `uv run pytest -n0 tests/test_docs*.py`) or use `--all`.

If you change anything under `kiro/`, also run these from the repository root:

```bash
bash kiro/guard/test-guard.sh
python3 -m py_compile kiro/kr-remote kiro/healthcheck.py kiro/guard/hooks/guard.py
bash -n kiro/run.sh kiro/guard/hooks/run-guard.sh kiro/guard/test-guard.sh
(cd kr && uv run ruff check --config ../kiro/ruff.toml ../kiro/kr-remote ../kiro/healthcheck.py ../kiro/guard/hooks/guard.py)
```

`test-guard.sh` needs only bash, python3, git and `/tmp`, and takes about 30 s on 8 cores (cases run in parallel; `KR_GUARD_TEST_JOBS=1` runs them one by one). The `kiro/` Python runs on Python 3.9, so use a 3.9 interpreter for `py_compile`; `kiro/ruff.toml` sets the lint target to `py39`.

CI also runs cfn-lint and Checkov on the templates, Bandit and Semgrep, `pip-audit`, gitleaks, and an image job (ShellCheck, Hadolint, a build and a Trivy scan). See [.github/workflows/ci.yml](.github/workflows/ci.yml).

The Windows and macOS test jobs run only in the upstream repository (the one named in the CI workflow's `if` condition, which at this writing still names `UBC-CIC/Kiro-AgentCore`, not the repository the install lines use; changing it is a workflow edit for the owner). A fork (for example Owen-Wangg/Kiro-AgentCore) runs the two Linux test jobs, because GitHub bills a private fork's Windows minutes at 2x and macOS minutes at 10x against the fork owner's quota. Code with Windows or macOS paths is checked only after it reaches upstream, so keep such changes small.

## Code style

- Line length is 120 (ruff, configured in `kr/pyproject.toml`). Follow the style of the file you edit.
- `kiro/kr-remote` runs in the microVM on the system Python 3.9, so keep it compatible.
- Pin versions and commit lock files. See [Dependency Management](docs/dependency-management.md).
- Never put keys or tokens in code, tests, logs or docs.
- Keep ns engine-neutral. Do not add an organization's files, names or rules as a default. A team's own standards belong in the team steering bundle (see the [Modification Guide](docs/modification-guide.md#team-steering-bundle)).
- Keep the CloudFormation templates least-privilege, and explain any new IAM permission in your pull request.

## Demo assets and recordings

Never put the output of `ns doctor`, `ns whoami` or `ns status` in a screenshot, recording or doc: they print your AWS account id, profile and bucket names. Use generated demo data (the office's `?demo=1`) and say so in the caption.

## Docs

`kr/tests/test_docs.py` fails when docs and code disagree:

- relative markdown links in the README and `docs/` must resolve;
- every path in the README `Directories` tree must exist;
- every `ns` command in `ns --help` must appear in `docs/user-guide.md`, and every `ns` command used there must exist;
- every `ns <command> --flag` written in the docs must exist in `kr/src/nightshift/cli.py`, and no doc may run `ns stop` with a bare session ID (it takes `--session`);
- every `ARG ..._VERSION` in `kiro/Dockerfile` must appear in the pinned versions table of `docs/dependency-management.md` with the same value.

When you add or change a command, a template parameter or a file, update the matching guide and add a changelog fragment `docs/changes/<slug>.md` (format in [docs/changes/README.md](docs/changes/README.md)). Do not edit [docs/changelog.md](docs/changelog.md) by hand; `python tools/build_changelog.py` assembles the fragments. Do not state in a guide something the code does not do. The [Security Guide](docs/security-guide.md) separates "Implemented" from "Recommended" on purpose.

## Commits and pull requests

- Work on a branch, not on `main`.
- Use [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<scope>): <Subject>`, with types `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `chore` and `ci`. Use the imperative mood, a capitalized subject of at most 50 characters and no trailing period. Wrap the body at 72 characters and reference issues as `Refs #N`.
- In the pull request, say what changed, why, and how you tested it.

## Security problems

See [SECURITY.md](SECURITY.md) for how to report a vulnerability, and the [Code of Conduct](CODE_OF_CONDUCT.md) for how we work together. Do not post keys, tokens or exploit details in a public issue. For a leak in a deployed account, follow the [incident runbook](docs/security-guide.md#incident-runbook).
