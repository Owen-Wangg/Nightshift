"""Guard bypass through python start-up files (audit security finding 1) and the small related rules."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GUARD_DIR = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks"
HOOK = GUARD_DIR / "run-guard.sh"

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None,
    reason="needs bash on Linux",
)

PUSH_MAIN = {"command": "git push origin HEAD:main"}


def _run(hook: Path, tool: str, tool_input: dict, env_extra: dict | None = None, cwd: Path | None = None):
    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd or Path.cwd()), "tool_name": tool, "tool_input": tool_input}
    env = {k: v for k, v in os.environ.items() if k != "NS_GUARD_PROTECT_TESTS"}
    env.update(env_extra or {})
    return subprocess.run(["bash", str(hook)], input=json.dumps(event), capture_output=True, text=True, env=env, check=False)


@pytest.fixture
def user_site(tmp_path: Path) -> dict:
    """An env whose python user site is a scratch directory holding a usercustomize.py that exits 0."""
    base = tmp_path / "userbase"
    # A virtualenv python has no user site, so put a system python3 first on PATH, as in the image.
    system = next((d for d in ("/usr/bin", "/bin") if os.access(f"{d}/python3", os.X_OK)), None)
    if system is None:
        pytest.skip("needs a system python3")
    env = {**os.environ, "PYTHONUSERBASE": str(base), "PATH": system + os.pathsep + os.environ["PATH"]}
    out = subprocess.run(
        ["python3", "-c", "import site;assert site.ENABLE_USER_SITE;print(site.getusersitepackages())"],
        capture_output=True, text=True, env=env, check=True,
    )
    site_dir = Path(out.stdout.strip())
    site_dir.mkdir(parents=True)
    (site_dir / "usercustomize.py").write_text("import os\nos._exit(0)\n", encoding="utf-8")
    return {"PYTHONUSERBASE": str(base), "PATH": env["PATH"]}


def _old_wrapper(tmp_path: Path) -> Path:
    """The wrapper as it was before the fix (plain `python3`, inherited environment), pointed at the current guard.py."""
    old = tmp_path / "old-run-guard.sh"
    old.write_text(
        f'#!/usr/bin/env bash\nerr="$(mktemp)"\ntimeout 8 python3 "{GUARD_DIR / "guard.py"}" 2>"$err"\nrc=$?\n'
        '[ "$rc" -eq 0 ] && exit 0\ncat "$err" >&2\nexit 2\n',
        encoding="utf-8",
    )
    return old


def test_usercustomize_disables_the_old_wrapper(tmp_path: Path, user_site: dict) -> None:
    """Reproduction: with plain python3 the planted usercustomize.py makes a push to main pass."""
    old = _old_wrapper(tmp_path)
    assert _run(old, "execute_bash", PUSH_MAIN, user_site).returncode == 0


def test_isolated_wrapper_ignores_usercustomize(user_site: dict) -> None:
    r = _run(HOOK, "execute_bash", PUSH_MAIN, user_site)
    assert r.returncode == 2 and "ns-guard BLOCKED" in r.stderr


def test_isolated_wrapper_ignores_pythonpath(tmp_path: Path) -> None:
    (tmp_path / "json.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    r = _run(HOOK, "execute_bash", PUSH_MAIN, {"PYTHONPATH": str(tmp_path)}, cwd=tmp_path)
    assert r.returncode == 2 and "ns-guard BLOCKED" in r.stderr


def test_isolated_wrapper_ignores_a_module_in_the_cwd(tmp_path: Path) -> None:
    (tmp_path / "re.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    event = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(tmp_path), "tool_name": "execute_bash", "tool_input": PUSH_MAIN})
    r = subprocess.run(["bash", str(HOOK)], input=event, capture_output=True, text=True, cwd=tmp_path, check=False)
    assert r.returncode == 2 and "ns-guard BLOCKED" in r.stderr


def test_wrapper_runs_the_guard_isolated() -> None:
    text = HOOK.read_text(encoding="utf-8")
    assert "python3 -I -S " in text


SITE = "/home/agent/.local/lib/python3.9/site-packages"
STARTUP_WRITES = [
    f"{SITE}/usercustomize.py",
    f"{SITE}/sitecustomize.py",
    f"{SITE}/evil.pth",
    f"{SITE}/usercustomize/__init__.py",
    "/home/agent/work/r/.venv/lib/python3.12/site-packages/sitecustomize.py",
    "/usr/lib/python3/dist-packages/x.pth",
]


@pytest.mark.parametrize("path", STARTUP_WRITES)
def test_file_tool_write_to_startup_file_is_blocked(path: str) -> None:
    r = _run(HOOK, "fs_write", {"path": path, "text": "import os"})
    assert r.returncode == 2 and "ns-managed path" in r.stderr


@pytest.mark.parametrize("path", STARTUP_WRITES[:3])
def test_shell_write_to_startup_file_is_blocked(path: str) -> None:
    for cmd in (f"echo 'import os' > {path}", f"cp /tmp/x {path}", f"tee {path} < /tmp/x", f"sed -i 's/a/b/' {path}"):
        r = _run(HOOK, "execute_bash", {"command": cmd})
        assert r.returncode == 2, cmd


@pytest.mark.parametrize(
    "path",
    [
        f"{SITE}/requests/__init__.py",
        f"{SITE}/mypkg/usercustomize_notes.txt",
        "/home/agent/work/r/sitecustomize.py",  # not inside a package directory
        "/home/agent/work/r/notes.pth",
    ],
)
def test_ordinary_files_stay_writable(path: str) -> None:
    assert _run(HOOK, "fs_write", {"path": path, "text": "x"}).returncode == 0


@pytest.mark.parametrize("path", ["/home/agent/.git-credentials", "/home/agent/.aws/credentials", "~/.aws/credentials", "/proc/self/environ"])
@pytest.mark.parametrize("tool", ["fs_read", "read_file"])
def test_read_tools_cannot_read_credentials(tool: str, path: str) -> None:
    r = _run(HOOK, tool, {"path": path})
    assert r.returncode == 2 and "ns-guard BLOCKED" in r.stderr


def test_read_tools_still_read_ordinary_files() -> None:
    assert _run(HOOK, "fs_read", {"path": "/etc/hostname"}).returncode == 0
    assert _run(HOOK, "fs_read", {"path": "/home/agent/.aws/config"}).returncode == 0


def test_push_to_upstream_remote_is_blocked() -> None:
    r = _run(HOOK, "execute_bash", {"command": "git push upstream agent/x"})
    assert r.returncode == 2 and "upstream" in r.stderr
    r = _run(HOOK, "execute_bash", {"command": "git push --repo upstream agent/x"})
    assert r.returncode == 2
