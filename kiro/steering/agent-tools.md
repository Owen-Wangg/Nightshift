---
inclusion: manual
---

# Agent tools: Python, browser, machine

## Python Projects

- The system `python3` (3.9) belongs to the image's own tools. Don't use it for project work, and never run `pip install` outside a virtual environment.
- Use `uv`, which is preinstalled. It reads `.python-version` and `requires-python` and downloads the right Python version without root: `uv sync`, `uv run pytest`, `uv run --python 3.12 ...`, or `uv python install 3.12`.
- Without uv files in the project, create a virtual environment first: `uv venv --python <version> .venv`, then `uv pip install -r requirements.txt` and `.venv/bin/python ...`.

## Browser Testing

- For quick checks of a running app (does the page load, does a flow work, what does it look like), use `playwright-cli`, which is preinstalled. Always pass `--browser=chromium` to `open`; Google Chrome is not available on this machine. Run `playwright-cli --help` for commands.
- Save screenshots under `/mnt/s3files/screenshots/<branch>/` (shared storage, kept after the session ends). `<branch>` such as `agent/foo` nests, so `mkdir -p` the folder first. If `/mnt/s3files` is not mounted, save under the working directory and say so. List the paths in your final output. The developer downloads them with `kr fetch`.
- For repeatable tests that belong in the repo, write `@playwright/test` specs and run them with the project's test command.
- Start the app's dev server in the background first (for example `npm run dev -- --host 127.0.0.1 &`), wait for it to respond, and stop it when you are done.

## Tools on this machine

- Preinstalled: git, Node.js 24, npm, TypeScript, ts-node, the AWS CDK CLI (`cdk`), the AWS CLI v2 (`aws`), uv with Python 3.12, gcc, g++, make, zip, jq, tmux and Playwright with Chromium.
- Not available: Docker or Podman (a container image build must run in CodeBuild), `sudo`, `gh`, Java, Go and Rust. The machine is arm64.
- AWS credentials: by default this machine's role can do nothing in AWS beyond what kr needs, so `aws` and `cdk` calls that reach AWS fail. `cdk synth` works offline. If the developer enabled `--aws-access view`, the role can list and describe resources (`cdk diff` may work, but this has not been verified), but nothing can be created, changed or deleted. Never try to work around a denied AWS call.
