"""kiro/warmup.py runs its independent steps in a thread pool: unique names, soft failures, new pre-reads."""

import importlib.util
import sys
import threading
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kiro/warmup.py runs in the Linux image")


def _load():
    spec = importlib.util.spec_from_file_location("kr_warmup_par", KIRO / "warmup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stub_tools(wu, monkeypatch):
    monkeypatch.setattr(wu.shutil, "which", lambda name: None)
    monkeypatch.setattr(wu, "KR_PYTHON", "/nonexistent/python")
    monkeypatch.setattr(wu, "KR_REMOTE", "/nonexistent/kr-remote")
    monkeypatch.setattr(wu, "GUARD_HOOK", "/nonexistent/run-guard.sh")


def test_pool_has_eight_workers_and_big_reads_are_submitted_first(monkeypatch):
    wu = _load()
    _stub_tools(wu, monkeypatch)
    seen = {}

    class FakePool:
        def __init__(self, max_workers):
            seen["workers"], seen["names"] = max_workers, []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def submit(self, fn, *args):
            seen["names"].append(args[0] if fn is wu.step else "git")

    monkeypatch.setattr(wu, "ThreadPoolExecutor", FakePool)
    assert wu.main() == 0
    assert seen["workers"] == 8
    assert seen["names"][:3] == ["claude", "kiro-cli", "git"]
    assert {"aws", "jq", "guard-hook", "playwright"} <= set(seen["names"])


def test_every_step_logs_and_a_failing_step_does_not_fail_the_warmup(monkeypatch, capsys):
    wu = _load()
    _stub_tools(wu, monkeypatch)
    monkeypatch.setattr(wu, "warm_tmux", lambda: (_ for _ in ()).throw(OSError("boom")))
    assert wu.main() == 0
    err = capsys.readouterr().err
    for name in ("claude", "kiro-cli", "job-start", "cold-git", "cold-boto", "aws", "jq", "guard-hook", "playwright", "tmux"):
        assert f"[warmup] {name} " in err
    assert "tmux" in err and "failed: OSError" in err and "[warmup] done" in err
    assert err.index("] job-start ") < err.index("] cold-git ")  # git steps stay sequential


def test_git_steps_use_separate_folders_and_run_in_one_thread(tmp_path, monkeypatch):
    wu = _load()
    folders, threads = [], set()

    def record(folder):
        folders.append(folder)
        threads.add(threading.get_ident())
        return True

    monkeypatch.setattr(wu, "warm_job_start", record)
    monkeypatch.setattr(wu, "warm_exec_git", record)
    wu.warm_git_steps(str(tmp_path))
    assert len(set(folders)) == 2 and len(threads) == 1


def test_tmux_session_name_is_unique_per_call(monkeypatch):
    wu = _load()
    names = []
    monkeypatch.setattr(wu, "run", lambda args, **k: names.append(args[-1] if args[1] == "kill-session" else args[4]) or True)
    wu.warm_tmux()
    wu.warm_tmux()
    assert names[0] == names[1] and names[2] == names[3] and names[0] != names[2]


def test_guard_hook_runs_once_with_harmless_json(tmp_path, monkeypatch):
    wu = _load()
    hook = tmp_path / "run-guard.sh"
    hook.write_text("#!/bin/bash\n", encoding="utf-8")
    monkeypatch.setattr(wu, "GUARD_HOOK", str(hook))
    calls = []
    monkeypatch.setattr(wu, "run", lambda args, **k: calls.append((args, k)) or True)
    assert wu.warm_guard() is True
    assert calls == [(["bash", str(hook)], {"stdin_text": wu.GUARD_JSON})]
    monkeypatch.setattr(wu, "GUARD_HOOK", str(tmp_path / "missing"))
    assert wu.warm_guard() is False


def test_tool_prereads_skip_missing_tools_and_playwright_is_optional(monkeypatch):
    wu = _load()
    monkeypatch.setattr(wu.shutil, "which", lambda name: None)
    assert wu.warm_tool("jq", "--version") is False
    assert wu.warm_playwright() is True


@linux_only
def test_tool_preread_reads_then_runs_the_binary(monkeypatch):
    wu = _load()
    monkeypatch.setattr(wu.shutil, "which", lambda name: sys.executable)
    ran = []
    monkeypatch.setattr(wu, "run", lambda args, **k: ran.append(args) or True)
    assert wu.warm_tool("jq", "--version") is True
    assert ran == [[sys.executable, "--version"]]


def test_chromium_and_node_tools_are_last_and_missing_tools_are_skipped(monkeypatch, tmp_path):
    wu = _load()
    _stub_tools(wu, monkeypatch)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    monkeypatch.setattr(wu.os.path, "expanduser", lambda p: str(tmp_path / "home"))
    assert wu.find_chromium() == "" and wu.warm_chromium() is False
    assert wu.warm_node_tools() is False


def test_chromium_reads_tree_then_runs_headless_on_about_blank(monkeypatch, tmp_path):
    wu = _load()
    tree = tmp_path / "chromium-1" / "chrome-linux"
    tree.mkdir(parents=True)
    (tree / "chrome").write_bytes(b"x")
    (tree / "icudtl.dat").write_bytes(b"y")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    calls = []
    monkeypatch.setattr(wu, "run", lambda args, **kw: calls.append((args, kw)) or True)
    assert wu.warm_chromium() is True
    assert calls[0][0][0] == str(tree / "chrome") and "--headless" in calls[0][0] and calls[0][0][-1] == "about:blank"
    assert calls[0][1] == {"strict": True}


def test_no_warmup_command_starts_after_the_deadline(monkeypatch, tmp_path):
    wu = _load()
    tree = tmp_path / "chromium-1"
    tree.mkdir()
    (tree / "chrome").write_bytes(b"x")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    monkeypatch.setattr(wu.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(wu, "_deadline", wu.time.monotonic() - 1)
    started = []
    monkeypatch.setattr(wu.subprocess, "run", lambda *a, **k: started.append(a))
    assert wu.warm_chromium() is False and wu.warm_node_tools() is False
    assert started == []


def test_strict_run_caps_the_timeout_at_what_is_left(monkeypatch):
    wu = _load()
    seen = {}
    monkeypatch.setattr(wu.os.path, "exists", lambda p: True)
    monkeypatch.setattr(wu, "_deadline", wu.time.monotonic() + 5)

    def fake(args, **kw):
        seen["t"] = kw["timeout"]
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(wu.subprocess, "run", fake)
    assert wu.run(["x"], strict=True) is True and seen["t"] <= 5
