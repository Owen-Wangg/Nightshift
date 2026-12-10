"""Claude must never be credited as a co-author: the managed settings turn the trailer off and the agent
steering forbids it (the owner had 178 commits rewritten to remove it)."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_managed_settings_turn_off_the_co_author_trailer():
    settings = json.loads((ROOT / "kiro" / "claude" / "managed-settings.json").read_text(encoding="utf-8"))
    assert settings["includeCoAuthoredBy"] is False
    # the guard hook must still be there: a broken settings file would switch it off
    assert settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "/opt/kr/guard/hooks/run-guard.sh"


def test_agent_steering_forbids_ai_co_author_lines():
    text = (ROOT / "kiro" / "steering" / "agent.md").read_text(encoding="utf-8")
    assert "Never add a `Co-Authored-By` trailer" in text