FROM public.ecr.aws/amazonlinux/amazonlinux:2023

RUN dnf install -y --allowerasing git curl nodejs npm python3 python3-pip jq tar gzip unzip which findutils && dnf clean all

RUN npm install -g typescript ts-node

# Non-root user
RUN useradd -m -d /home/agent -u 1000 agent

# Kiro CLI (installed as agent user so it lands in ~/.local/bin)
USER agent
ENV HOME=/home/agent
RUN curl -fsSL https://cli.kiro.dev/install | bash || true
USER root

# boto3 + awscurl for AgentCore Identity Token Vault and MCP tool calls
RUN pip3 install --quiet boto3 awscurl

COPY --chown=agent:agent healthcheck.py /app/healthcheck.py
COPY run.sh /app/run.sh
RUN chmod +x /app/run.sh && sed -i 's/\r$//' /app/run.sh

# Steering files (project-level instructions for kiro-cli)
RUN mkdir -p /home/agent/.kiro/steering && chown -R agent:agent /home/agent/.kiro
COPY --chown=agent:agent steering/agent.md /home/agent/.kiro/steering/agent.md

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
