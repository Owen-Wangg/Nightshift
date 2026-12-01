FROM public.ecr.aws/amazonlinux/amazonlinux:2023

# Base tooling plus the shared libraries headless Chromium needs (Playwright).
RUN dnf install -y --allowerasing git curl python3 python3-pip jq tar gzip xz unzip which findutils libatomic tmux \
      nss atk at-spi2-atk cups-libs libdrm libxkbcommon libXcomposite libXdamage libXrandr libXfixes \
      mesa-libgbm pango alsa-lib libxshmfence \
    && dnf clean all

# Node.js pinned from nodejs.org (AL2023's packaged Node lags behind), verified by SHA256.
# https://nodejs.org/dist/
ARG NODE_VERSION=26.14.0
RUN set -eux; \
    cd /tmp; \
    tarball="node-v${NODE_VERSION}-linux-arm64.tar.xz"; \
    curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/${tarball}"; \
    curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt"; \
    grep " ${tarball}\$" SHASUMS256.txt | sha256sum -c -; \
    tar -xJf "${tarball}" -C /usr/local --strip-components=1 --no-same-owner; \
    rm -f "${tarball}" SHASUMS256.txt; \
    node --version; npm --version

RUN npm install -g typescript ts-node

# Playwright CLI for agent-driven browser checks (token-efficient alternative to Playwright MCP).
# https://github.com/microsoft/playwright-cli
ARG PLAYWRIGHT_CLI_VERSION=0.1.25
RUN npm install -g "@playwright/cli@${PLAYWRIGHT_CLI_VERSION}"

# Non-root user
RUN useradd -m -d /home/agent -u 1000 agent

# Kiro CLI (installed as agent user so it lands in ~/.local/bin). Fail the build if it doesn't install.
USER agent
ENV HOME=/home/agent
RUN curl -fsSL https://cli.kiro.dev/install | bash && test -x /home/agent/.local/bin/kiro-cli
# Chromium for playwright-cli (Google Chrome has no Linux arm64 build), cached in ~/.cache/ms-playwright.
RUN playwright-cli install-browser chromium
USER root

# boto3 + awscurl for AgentCore Identity Token Vault and MCP tool calls
RUN pip3 install --quiet boto3 awscurl

COPY --chown=agent:agent healthcheck.py /app/healthcheck.py
COPY run.sh /app/run.sh
COPY job.sh /app/job.sh
COPY git-credential-tokenvault /app/git-credential-tokenvault
RUN chmod +x /app/run.sh /app/job.sh /app/git-credential-tokenvault \
    && sed -i 's/\r$//' /app/run.sh /app/job.sh /app/git-credential-tokenvault \
    && git config --system credential.helper /app/git-credential-tokenvault

# Steering files (global instructions for kiro-cli): agent.md plus the UBC-CIC standards.
RUN mkdir -p /home/agent/.kiro/steering && chown -R agent:agent /home/agent/.kiro
COPY --chown=agent:agent steering/ /home/agent/.kiro/steering/

ARG GIT_USER_NAME="Agent"
ARG GIT_USER_EMAIL="agent@example.com"
RUN git config --global user.name "${GIT_USER_NAME}" && \
    git config --global user.email "${GIT_USER_EMAIL}" && \
    git config --global --add safe.directory '*' && \
    su - agent -c "git config --global user.name '${GIT_USER_NAME}' && git config --global user.email '${GIT_USER_EMAIL}'"

ENV PATH="/home/agent/.local/bin:${PATH}"
WORKDIR /app
EXPOSE 8080
USER agent

CMD ["python3", "/app/healthcheck.py"]
