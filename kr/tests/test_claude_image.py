"""Claude Code in the agent image: pinned install and managed settings."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "kiro/Dockerfile").read_text(encoding="utf-8")
SETTINGS = json.loads((ROOT / "kiro/claude/managed-settings.json").read_text(encoding="utf-8"))


def test_dockerfile_pins_claude_version_and_checksum():
    version = re.search(r"^ARG CLAUDE_CODE_VERSION=(\d+\.\d+\.\d+)$", DOCKERFILE, re.MULTILINE)
    sha = re.search(r"^ARG CLAUDE_CODE_SHA256=([0-9a-f]{64})$", DOCKERFILE, re.MULTILINE)
    assert version and sha
    assert "linux-arm64/claude" in DOCKERFILE
    assert 'echo "${CLAUDE_CODE_SHA256}  claude" | sha256sum -c -' in DOCKERFILE
    assert "/usr/local/bin/claude" in DOCKERFILE


def test_dockerfile_installs_claude_files_and_managed_settings():
    assert "COPY --chown=root:root claude/ /opt/kr/claude/" in DOCKERFILE
    assert "chmod 0755 /opt/kr/claude/kr-claude-log" in DOCKERFILE
    assert "/etc/claude-code/managed-settings.json" in DOCKERFILE
    assert "-m 0644 -o root -g root /opt/kr/claude/managed-settings.json" in DOCKERFILE


def test_dockerignore_allows_claude_folder():
    assert "!claude" in (ROOT / "kiro/.dockerignore").read_text(encoding="utf-8").splitlines()


def test_managed_settings_guard_hook():
    entries = SETTINGS["hooks"]["PreToolUse"]
    assert len(entries) == 1
    assert entries[0]["matcher"] == "*"
    (hook,) = entries[0]["hooks"]
    assert hook["type"] == "command"
    assert hook["command"] == "/opt/kr/guard/hooks/run-guard.sh"
    assert hook["timeout"] == 10


def test_managed_settings_env_and_lockdown():
    env = SETTINGS["env"]
    for name in (
        "DISABLE_TELEMETRY",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
        "DISABLE_AUTOUPDATER",
        "DISABLE_ERROR_REPORTING",
    ):
        assert env[name] == "1"
    assert SETTINGS["allowManagedHooksOnly"] is True
    assert SETTINGS["disableAllHooks"] is False
    assert SETTINGS["enableAllProjectMcpServers"] is False
    assert "model" not in SETTINGS
    assert not any(k.startswith("ANTHROPIC_") for k in env)
