"""A temp copy of kiro/guard/hooks with a compiled guard.pyc, as the VM image ships it (see test-guard.sh).

The repo has no guard.pyc, so every hook call from the checkout compiles about 2400 lines first (79 ms
against 53 ms). `guard_hooks` builds the copy once per xdist worker; `use_compiled_hook` points a test
module's HOOK (and GUARD_PY, which the launcher tests run with the test interpreter) at it for one test.
test_guard_pyc.py keeps the stale and missing pyc fallback cases.
"""
import os
import py_compile
import shutil
import subprocess
from pathlib import Path

import pytest

SRC_HOOKS = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks"
SYSTEM_PYTHON = "/usr/bin/python3"
_COMPILE = "import py_compile,sys; py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)"


@pytest.fixture(scope="session")
def guard_hooks(tmp_path_factory) -> dict:
    """{'dir': hooks copy, 'wrapper': run-guard.sh, 'py': a compiled file the test interpreter can run}."""
    d = tmp_path_factory.mktemp("guard-hooks") / "hooks"
    shutil.copytree(SRC_HOOKS, d)
    src = d / "guard.py"
    if os.path.exists(SYSTEM_PYTHON):
        pyc = d / "guard.pyc"
        r = subprocess.run([SYSTEM_PYTHON, "-c", _COMPILE, str(src), str(pyc)], capture_output=True, check=False)
        if r.returncode == 0:
            st = src.stat()  # newer than the source whatever the timestamp granularity
            os.utime(pyc, (st.st_atime + 5, st.st_mtime + 5))
    run_pyc = d / "guard-run.pyc"
    py_compile.compile(str(src), cfile=str(run_pyc), doraise=True)
    return {"dir": d, "wrapper": d / "run-guard.sh", "py": run_pyc}


def use_compiled_hook(monkeypatch, module, guard_hooks: dict) -> None:
    """Point module.HOOK (and module.GUARD_PY when it has one) at the compiled copy; undone by monkeypatch."""
    if hasattr(module, "HOOK"):
        monkeypatch.setattr(module, "HOOK", guard_hooks["wrapper"])
    if hasattr(module, "GUARD_PY"):
        monkeypatch.setattr(module, "GUARD_PY", guard_hooks["py"])
