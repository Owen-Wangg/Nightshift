# Nightshift (`ns`)

Nightshift runs coding agents (Claude Code on Amazon Bedrock by default, or Kiro) and ordinary shell commands on a private Amazon Bedrock AgentCore microVM in your own AWS account, so your laptop stays free. Code changes come back as a pushed `agent/*` branch.

Commands: `ns` (alias `night`; the old `kr` still works).

## Install

```bash
uv tool install "git+https://github.com/Owen-Wangg/Nightshift#subdirectory=kr"   # a fork replaces the owner
ns --help
```

Needs Python 3.10+. It is not published on PyPI. Setting up the AWS side (`ns onboard`, or `ns admin` for a lead) is covered in the repository docs.

## Learn more

- [Project README](https://github.com/Owen-Wangg/Nightshift#readme)
- [Documentation](https://github.com/Owen-Wangg/Nightshift/tree/main/docs)
- [Security policy](https://github.com/Owen-Wangg/Nightshift/blob/main/SECURITY.md)

Created and maintained by Owen Wang. Released under the MIT License (see `LICENSE`).
