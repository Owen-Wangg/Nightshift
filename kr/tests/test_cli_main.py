"""kr main(): stream setup."""

from __future__ import annotations

import io
import sys

from kiro_remote import cli


def test_main_reconfigures_stdin_too(monkeypatch):
    seen = []

    class Stream(io.StringIO):
        def reconfigure(self, **kwargs):
            seen.append(kwargs["encoding"])

    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, Stream())
    monkeypatch.setattr(cli, "_dispatch", lambda args: 0)
    cli.main(["sessions"])
    assert seen == ["utf-8"] * 3
