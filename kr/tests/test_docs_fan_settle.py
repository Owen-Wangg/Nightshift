"""The docs must state the wait `kr fan --stop-when-done` really uses after the last exit_code."""
import re
from pathlib import Path

from kiro_remote import commands

ROOT = Path(__file__).resolve().parents[2]


def test_fan_settle_window_is_what_the_docs_say():
    # The code waits until LOG_SETTLE_WINDOW (60 s) after the newest exit_code was written;
    # FAN_GRACE_SECONDS (20 s) is only the fallback when S3 gives no time.
    assert commands.LOG_SETTLE_WINDOW == 60
    assert commands.FAN_GRACE_SECONDS == 20
    for name in ("docs/user-guide.md", "docs/changelog.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert re.search(r"60 (s|seconds)", text.split("stop-when-done", 1)[1]), name
        assert "waits 20 s after the last" not in text, name
        assert "it waits 20 seconds for the final log lines" not in text, name
