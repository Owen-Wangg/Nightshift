"""Version skew between the kr CLI and kr-remote in the image (PR #42 contracts)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kiro_remote import commands as c
from kiro_remote.config import KrError

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote is Linux VM code")


@pytest.fixture()
def rem():
    loader = importlib.machinery.SourceFileLoader("kr_remote_compat", str(SCRIPT))
    spec = importlib.util.spec_from_loader("kr_remote_compat", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class _Remote:
    session_id = "sess-0123456789"

    def __init__(self, reply):
        self.reply = reply

    def run(self, command, **kwargs):
        return 2, self.reply


def test_import_bundle_error_text_reaches_the_user(monkeypatch, tmp_path):
    """The image answers a rejected spec with {"reason": "error", "error": "<why>"} and no "detail"."""
    reply = json.dumps({"ok": False, "reason": "error", "error": "bundle ref must be a refs/kr/ name"})
    snap = SimpleNamespace(path=tmp_path / "b", kind="files", size=1, ref="refs/kr/exec-x")
    snap.path.write_bytes(b"x")
    monkeypatch.setattr(c, "_upload_snapshot", lambda *a, **k: snap)
    ctx = SimpleNamespace(cfg=SimpleNamespace(developer="jane"))
    with pytest.raises(KrError, match="bundle ref must be a refs/kr/ name"):
        c._import_changes(ctx, _Remote(reply), Path("."), "j1", {"slug": "o/r"}, history=True)


@linux_only
def test_urls_with_a_trailing_newline_are_rejected(rem):
    spec = {"mode": "run", "prompt": "x", "repo": {"slug": "o/r", "upstream": "https://github.com/o/r.git\n"}}
    with pytest.raises(rem.JobError):
        rem.validate_spec(spec)
    assert rem.BUNDLE_REF_PATTERN.match("refs/kr/exec-abc123")
    assert not rem.BUNDLE_REF_PATTERN.match("refs/kr/exec-abc\n")


@linux_only
def test_specs_from_an_older_cli_still_validate(rem):
    run = {"mode": "run", "prompt": "x", "base": None, "model": None, "protect_tests": False,
           "repo": {"slug": "o/r", "upstream": "https://github.com/o/r.git", "fork": None}}
    rem.validate_spec(run)
    rem.validate_spec({**run, "repo": {**run["repo"], "fork": "https://github.com/me/r.git"}})
    rem.validate_spec({"mode": "exec", "command": "ls", "repo": {"slug": "local/x", "upstream": None, "remotes": []}})


@linux_only
def test_import_bundle_accepts_null_remotes(rem, monkeypatch):
    """A spec with "remotes": null is valid for start (validate_spec), so import-bundle must not crash on it."""
    monkeypatch.setenv("KR_DEVELOPER", "jane")
    monkeypatch.setattr(rem, "load_runtime_env", lambda: None)
    monkeypatch.setattr(rem, "job_dir", lambda job: Path("/nonexistent/job"))
    spec = {"repo": {"slug": "o/r", "remotes": None}, "bundle": {"key": "exchange/jane/k", "ref": "refs/kr/exec-a"}}
    monkeypatch.setattr(rem, "ensure_cache", lambda *a, **k: (_ for _ in ()).throw(rem.JobError("reached cache")))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(spec)))
    with pytest.raises(rem.JobError, match="reached cache"):  # got past the remotes check
        rem.cmd_import_bundle("j1")
