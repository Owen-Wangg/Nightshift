# Pinned by digest; Dependabot (docker ecosystem) proposes updates. Tag: 2023.
FROM public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:fac8d9a44a3e7aa9bdff0457e32af541b2b317fe9673bf6cca3f0fc61f4670db
LABEL org.opencontainers.image.title="kr agent" \
      org.opencontainers.image.description="Kiro CLI and Claude Code (two agent engines), Node, uv, AWS CLI, AWS CDK and Playwright for AgentCore Runtime (kr)" \
      org.opencontainers.image.source="https://github.com/Owen-Wangg/Kiro-AgentCore"

# Fail a RUN step when any command in a pipe fails (hadolint DL4006).
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# This image is arm64-only (AgentCore Runtime and the CodeBuild project are arm64): the Node and uv
# downloads below are arm64 builds, so build it on arm64 hardware.
# Fail early and clearly on other architectures, before the arm64 downloads below.
RUN test "$(uname -m)" = aarch64 || { echo "ERROR: this image builds on arm64 only (got $(uname -m))" >&2; exit 1; }
# Base tooling plus the shared libraries headless Chromium needs (Playwright). Weak dependencies stay
# installed on purpose: skipping them (install_weak_deps=False) saved only 4.5 MB of about 950 MB.
RUN dnf install -y --allowerasing git curl python3 python3-pip jq tar gzip xz unzip which findutils libatomic tmux zip gcc gcc-c++ make awscli-2 \
      nss atk at-spi2-atk cups-libs libdrm libxkbcommon libXcomposite libXdamage libXrandr libXfixes \
      mesa-libgbm pango alsa-lib libxshmfence \
    && dnf clean all \
    && rm -rf /var/cache/dnf

# Node.js 24 LTS, pinned from nodejs.org and verified by SHA256.
# The checksum is pinned here rather than read from SHASUMS256.txt on the same host, so a tampered or
# replaced tarball fails the build. On a version bump, take the new value from
# https://nodejs.org/dist/v<VERSION>/SHASUMS256.txt (the node-v<VERSION>-linux-arm64.tar.xz line).
ARG NODE_VERSION=24.23.0
ARG NODE_SHA256=2887a787e600588c0bac69748f8544b5627aff1e6957634225e6f59940297d7b
RUN set -eux; \
    cd /tmp; \
    tarball="node-v${NODE_VERSION}-linux-arm64.tar.xz"; \
    curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/${tarball}"; \
    echo "${NODE_SHA256}  ${tarball}" | sha256sum -c -; \
    tar -xJf "${tarball}" -C /usr/local --strip-components=1 --no-same-owner \
      --exclude='CHANGELOG.md' --exclude='README.md' --exclude='LICENSE'; \
    rm -f "${tarball}"; \
    node --version; npm --version

# Versions are pinned to what the current image ships, so a rebuild can't change them silently.
# Update them on purpose: npm view typescript version, npm view ts-node version.
# TypeScript 7 is the native port with no JS API, which ts-node needs, so stay on 5.x.
ARG TYPESCRIPT_VERSION=5.9.3
ARG TS_NODE_VERSION=10.9.2
# AWS CDK CLI for CDK v2 projects (cdk synth, cdk diff). Check the latest with: npm view aws-cdk version
ARG AWS_CDK_VERSION=2.1149.0
RUN npm install -g "typescript@${TYPESCRIPT_VERSION}" "ts-node@${TS_NODE_VERSION}" "aws-cdk@${AWS_CDK_VERSION}" \
    && echo 'console.log(1)' > /tmp/t.ts && ts-node /tmp/t.ts && tsc --version && cdk --version \
    && rm -f /tmp/t.ts && npm cache clean --force

# uv: per-project Python versions and virtual environments, without root and without
# touching the system Python 3.9 that kr's own scripts use. https://docs.astral.sh/uv/
# Checksum pinned for the same reason as Node; on a bump take it from the release's
# uv-aarch64-unknown-linux-gnu.tar.gz.sha256 file.
ARG UV_VERSION=0.13.12
ARG UV_SHA256=33566e9a9736a658745e843cae59e9d749c46b370ec1a96394a1bbae4cfc64bc
RUN set -eux; \
    cd /tmp; \
    tarball="uv-aarch64-unknown-linux-gnu.tar.gz"; \
    curl -fsSLO "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${tarball}"; \
    echo "${UV_SHA256}  ${tarball}" | sha256sum -c -; \
    tar -xzf "${tarball}" -C /usr/local/bin --strip-components=1 --no-same-owner; \
    rm -f "${tarball}"; \
    uv --version

# Claude Code, an agent engine next to Kiro CLI (kr --engine claude). Official native linux-arm64 (glibc) binary
# from Anthropic's release bucket, not the npm package: it needs no Node at run time and the vendor
# publishes a per-platform SHA-256 in the release manifest. As with Node and uv, the checksum is pinned
# here so a replaced binary fails the build. On a bump take both values from
# https://downloads.claude.ai/claude-code-releases/<VERSION>/manifest.json (platforms.linux-arm64.checksum).
# Installed in /usr/local/bin, so it is on PATH for every user and the agent cannot replace it.
ARG CLAUDE_CODE_VERSION=2.1.341
ARG CLAUDE_CODE_SHA256=b406fb810df10643416b6699bcab0c64a4bb6c7a766b5c09a591ae0f7d3f6b91
RUN set -eux; \
    cd /tmp; \
    curl -fsSLo claude "https://downloads.claude.ai/claude-code-releases/${CLAUDE_CODE_VERSION}/linux-arm64/claude"; \
    echo "${CLAUDE_CODE_SHA256}  claude" | sha256sum -c -; \
    install -m 0755 -o root -g root claude /usr/local/bin/claude; \
    rm -f claude; \
    test "$(od -An -tx1 -j18 -N1 /usr/local/bin/claude | tr -d ' ')" = b7; \
    claude --version | grep -F "${CLAUDE_CODE_VERSION}"

# Playwright CLI for agent-driven browser checks (token-efficient alternative to Playwright MCP).
# https://github.com/microsoft/playwright-cli
ARG PLAYWRIGHT_CLI_VERSION=0.1.25
RUN npm install -g "@playwright/cli@${PLAYWRIGHT_CLI_VERSION}" \
    && npm cache clean --force

# Non-root user
RUN useradd -m -d /home/agent -u 1000 agent

# Kiro CLI, an agent engine next to Claude Code (installed as agent user so it lands in ~/.local/bin). Fail the build if it doesn't install.
USER agent
ENV HOME=/home/agent
# --version pins the release. The installer checks the package's SHA-256, but it reads the
# expected value from the vendor's release manifest on the same host, so that guards against
# a damaged download, not a compromised vendor. No signature or fixed checksum is published for
# the installer script or the package, so neither is verified here beyond TLS. The script is
# downloaded to a file first: with a pipe, a failed download would hand an empty script to
# bash, which exits 0.
ARG KIRO_CLI_VERSION=3.8.1
RUN curl -fsSL -o /tmp/kiro-install.sh https://cli.kiro.dev/install \
    && bash /tmp/kiro-install.sh --version "${KIRO_CLI_VERSION}" \
    && rm -f /tmp/kiro-install.sh \
    && test -x /home/agent/.local/bin/kiro-cli
# Chromium for playwright-cli (Google Chrome has no Linux arm64 build), cached in ~/.cache/ms-playwright.
RUN playwright-cli install-browser chromium
# Python 3.12 and 3.10 (the oldest version kr supports, which CI
# tests), in uv's default per-user folder, so the first `uv run` doesn't download them. Other versions
# still download on demand. The cache clean drops what the installs left behind before the warm-up below.
# The 3.10 build bundles an older pip whose vendored certifi Trivy flags as CRITICAL. uv venvs never use the
# interpreter's pip, so it is removed there (3.12's bundled pip is current and stays).
RUN uv python install 3.12 3.10 && uv cache clean \
    && py310="$(uv python find 3.10)" \
    && site="$("$py310" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" \
    && rm -rf "$site"/pip "$site"/pip-*.dist-info "$(dirname "$py310")"/pip "$(dirname "$py310")"/pip3*
# Warm uv's cache with kr's locked dependencies (dev group included: pytest, pytest-xdist, ruff) for both
# Python versions, so `uv sync` / `uv run` in a fresh clone links packages from the cache instead of
# downloading them. The sync also installs an empty stand-in for the nightshift package, so uv builds it
# once per Python version and caches kr's build-system.requires (hatchling and its editable-install
# requirements); without them `uv sync --offline` in a fresh clone fails resolving the build backend.
# UV_CACHE_DIR is set in the runtime environment below, so the agent user finds it.
# kr/pyproject.toml and kr/uv.lock lie outside this build context (kiro/), so they must be in kiro/kr-lock/
# (kr admin build-image adds them to the zip; CI copies them there before docker build). Nothing is fetched
# from the network, so the cache matches the lock of the commit being built. A missing file fails the build,
# unless the build runs with --build-arg KR_LOCK_REQUIRED=0, which skips the warm-up with a warning.
ARG KR_LOCK_REQUIRED=1
ENV UV_CACHE_DIR=/home/agent/.cache/uv
COPY --chown=agent:agent pip-constraints.txt kr-lock/pyproject.tom[l] kr-lock/uv.loc[k] /tmp/kr-lock/
RUN set -eu; \
    cd /tmp/kr-lock; \
    if [ -s pyproject.toml ] && [ -s uv.lock ]; then \
      mkdir -p src/nightshift; touch src/nightshift/__init__.py README.md LICENSE; \
      pids=""; \
      for py in 3.12 3.10; do UV_PROJECT_ENVIRONMENT="/tmp/kr-venv-$py" uv sync --locked --python "$py" & pids="$pids $!"; done; \
      for pid in $pids; do wait "$pid"; done; \
    elif [ "$KR_LOCK_REQUIRED" = "0" ]; then \
      echo "WARNING: kiro/kr-lock/ has no pyproject.toml and uv.lock, uv cache not warmed" >&2; \
    else \
      echo "ERROR: kiro/kr-lock/pyproject.toml and kiro/kr-lock/uv.lock are missing. Copy kr/pyproject.toml and kr/uv.lock into kiro/kr-lock/ before docker build (kr admin build-image does it), or build with --build-arg KR_LOCK_REQUIRED=0 to skip the uv cache warm-up." >&2; \
      exit 1; \
    fi; \
    cd /; rm -rf /tmp/kr-lock /tmp/kr-venv-*; \
    du -sh "$UV_CACHE_DIR" || true
# Fail the build if the agent user cannot run the browser CLI the steering tells it to use.
RUN playwright-cli --version
USER root

# boto3 + awscurl for AgentCore Identity Token Vault and MCP tool calls
ARG SYSTEM_BOTO3_VERSION=1.42.97
ARG AWSCURL_VERSION=0.45

# kr's own tools (kr-remote, health check, key lookups) run from a dedicated virtual
# environment. Unlike the system site-packages, it ignores ~/.local, so packages a project
# installs with `pip install --user` can never replace the boto3 kr depends on.
# boto3 is pinned to a release known to work on the system Python 3.9 (same pin as the system install).
# pip-constraints.txt pins every transitive dependency of the /opt/kr venv install (regenerate it with uv;
# a test checks the two pins above against it). The system install can't use it: awscli-2's RPM owns
# packages such as awscrt, and pip cannot replace RPM-installed packages. It is removed in the same layer.
# One layer for both installs; --no-cache-dir keeps pip's download cache out of the image.
COPY --chown=root:root --chmod=0644 pip-constraints.txt /tmp/pip-constraints.txt
RUN pip3 install --quiet --no-cache-dir "boto3==${SYSTEM_BOTO3_VERSION}" "awscurl==${AWSCURL_VERSION}" \
    && python3 -m venv /opt/kr \
    && /opt/kr/bin/pip install --quiet --no-cache-dir --constraint /tmp/pip-constraints.txt "boto3==${SYSTEM_BOTO3_VERSION}" \
    && rm -f /tmp/pip-constraints.txt \
    && awscurl --help >/dev/null && aws --version && /opt/kr/bin/python -c 'import boto3'

# kr's launcher and tools are root-owned and not writable by the agent user, so a job cannot rewrite
# run.sh (which starts the guard) for later jobs on the same microVM. healthcheck.py is only read
# by the CMD below, so it needs no execute bit. The final check in this file fails the build if
# anything under /app or /opt/kr is writable by group or others, or owned by agent.
COPY --chown=root:root --chmod=0755 run.sh /app/run.sh
COPY --chown=root:root --chmod=0755 kr-remote /app/kr-remote
COPY --chown=root:root --chmod=0755 git-credential-tokenvault /app/git-credential-tokenvault
COPY --chown=root:root --chmod=0644 healthcheck.py /app/healthcheck.py
COPY --chown=root:root --chmod=0644 warmup.py /app/warmup.py
RUN sed -i 's/\r$//' /app/run.sh /app/kr-remote /app/git-credential-tokenvault \
    && chmod 0755 /app/run.sh /app/kr-remote /app/git-credential-tokenvault \
    && git config --system credential.helper /app/git-credential-tokenvault \
    && git config --system credential.https://github.com.useHttpPath true \
    && install -d -m 0755 -o agent -g agent /run/kr-job

# Guard layer for `kr run` jobs (see guard/README.md). Root-owned and not writable by the agent
# user, so a job cannot edit its own hook. run.sh copies the agent JSON files into ~/.kiro/agents at
# every launch. The guard is a heuristic safety net, not a hard control.
COPY --chown=root:root guard/ /opt/kr/guard/
RUN find /opt/kr/guard -type f -exec sed -i 's/\r$//' {} + \
    && chown -R root:root /opt/kr/guard \
    && chmod -R go-w,a+rX /opt/kr/guard \
    && chmod 0755 /opt/kr/guard/hooks/run-guard.sh /opt/kr/guard/hooks/guard.py /opt/kr/guard/test-guard.sh \
    && /usr/bin/python3 -c "import py_compile; py_compile.compile('/opt/kr/guard/hooks/guard.py', cfile='/opt/kr/guard/hooks/guard.pyc', doraise=True)" \
    && chmod 0644 /opt/kr/guard/hooks/guard.pyc \
    && test -x /opt/kr/guard/hooks/run-guard.sh

# Claude Code engine files (kr-claude-log and friends), root-owned like the guard. The managed settings
# register the guard as a PreToolUse hook for every tool. /etc/claude-code is Claude Code's highest-priority
# settings location, so a user or project settings file cannot override it (allowManagedHooksOnly also
# ignores user and project hooks).
COPY --chown=root:root claude/ /opt/kr/claude/
RUN find /opt/kr/claude -type f -exec sed -i 's/\r$//' {} + \
    && chown -R root:root /opt/kr/claude \
    && chmod -R go-w,a+rX /opt/kr/claude \
    && chmod 0755 /opt/kr/claude/kr-claude-log \
    && install -d -m 0755 -o root -g root /etc/claude-code \
    && install -m 0644 -o root -g root /opt/kr/claude/managed-settings.json /etc/claude-code/managed-settings.json \
    && jq -e . /etc/claude-code/managed-settings.json >/dev/null \
    && test -x /opt/kr/claude/kr-claude-log

# Steering files (global instructions for the agent, whichever engine runs): agent.md and agent-tools.md,
# plus the team's own bundle when kr admin build-image got --team-steering DIR (kiro/team-steering/).
RUN mkdir -p /home/agent/.kiro/steering && chown -R agent:agent /home/agent/.kiro
COPY --chown=agent:agent steering/ /home/agent/.kiro/steering/
# healthcheck.py is only an anchor: a COPY glob that matches nothing fails, and team-steerin[g]/ matches
# only when the bundle is there. Only the *.md files in /tmp/team-in are used.
COPY healthcheck.py team-steerin[g]/ /tmp/team-in/
# Headless kiro-cli 3.8.1 loads "auto" steering on every turn and never loads "fileMatch" files
# (tested in docs/research/headless-kiro-capabilities.md and the lean-steering round), and run.sh gives
# Claude Code the same split. A team file with front matter "inclusion: always" stays always-on; every other
# team file becomes "inclusion: manual", and agent.md tells the agent to read the ones that match the task.
RUN set -eu; \
    dest=/home/agent/.kiro/steering; \
    for f in /tmp/team-in/*.md; do \
      [ -f "$f" ] || continue; \
      name="$(basename "$f")"; \
      if [ -e "$dest/$name" ]; then echo "ERROR: team steering file $name has the name of a built-in steering file" >&2; exit 1; fi; \
      inc="$(awk 'NR==1 && $0!~/^---[ \t\r]*$/ {exit} NR>1 && /^---[ \t\r]*$/ {exit} NR>1 && /^inclusion:/ {sub(/^inclusion:[ \t]*/, ""); print; exit}' "$f" | tr -d "\r\"' ")"; \
      if [ "$inc" = always ]; then \
        cp "$f" "$dest/$name"; \
      else \
        { printf -- '---\ninclusion: manual\n---\n'; awk 'NR==1 && /^---[ \t\r]*$/ {fm=1; next} fm && /^---[ \t\r]*$/ {fm=0; next} !fm' "$f"; } > "$dest/$name"; \
      fi; \
    done; \
    rm -rf /tmp/team-in; \
    chown -R agent:agent "$dest"
# Fail the build if any steering file is neither always-on nor manual (for example one without an inclusion line).
RUN ! grep -L -E '^inclusion: (always|manual)[[:space:]]*$' /home/agent/.kiro/steering/*.md | grep .
# Fallback git identity. With kr, each developer's runtime sets GIT_USER_NAME and
# GIT_USER_EMAIL, and run.sh / kr-remote commit as that developer instead.
ARG GIT_USER_NAME="Agent"
ARG GIT_USER_EMAIL="agent@example.com"
RUN git config --global user.name "${GIT_USER_NAME}" && \
    git config --global user.email "${GIT_USER_EMAIL}" && \
    git config --global --add safe.directory '*' && \
    chown agent:agent /home/agent/.gitconfig

# Fail the build when the agent user could rewrite kr's own files (symlinks are skipped: their
# mode is always 777 and only the target counts).
RUN set -eu; \
    bad="$(find /app /opt/kr ! -type l \( -perm /022 -o -user agent -o -group agent \) -print)"; \
    if [ -n "$bad" ]; then echo "ERROR: writable by group/others or owned by agent:" >&2; echo "$bad" >&2; exit 1; fi

# Appended, not prepended: ~/.local/bin is writable by the agent, so it must never shadow /usr/bin tools
# (python3, timeout, git) that the guard hooks and run.sh call by bare name.
ENV PATH="${PATH}:/home/agent/.local/bin"
WORKDIR /app
EXPOSE 8080
USER agent

# -s -E: ignore ~/.local packages and PYTHON* variables, so nothing a project installs can break the health check.
CMD ["/opt/kr/bin/python", "-s", "-E", "/app/healthcheck.py"]
