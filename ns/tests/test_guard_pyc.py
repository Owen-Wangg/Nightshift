"""run-guard.sh runs guard.pyc when fresh and falls back to guard.py otherwise."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or not os.path.exists("/usr/bin/python3"),
    reason="hook uses absolute /usr/bin paths",
)

HOOKS = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "hooks"
PUSH = json.dumps({"tool_name": "execute_bash", "tool_input": {"command": "git push origin main"}})
OK = json.dumps({"tool_name": "execute_bash", "tool_input": {"command": "ls"}, "cwd": "/tmp"})


@pytest.fixture
def hooks(tmp_path):
    for n in ("guard.py", "run-guard.sh"):
        shutil.copy(HOOKS / n, tmp_path / n)
    return tmp_path


def run(d, ev):
    r = subprocess.run(["bash", str(d / "run-guard.sh")], input=ev, check=False, capture_output=True,
                       text=True, encoding="utf-8", timeout=30)
    return r.returncode, r.stderr


def compile_pyc(d):
    subprocess.run(["/usr/bin/python3", "-c",
                    "import py_compile,sys;py_compile.compile(sys.argv[1],cfile=sys.argv[2],doraise=True)",
                    str(d / "guard.py"), str(d / "guard.pyc")], check=True)
    st = (d / "guard.py").stat()
    os.utime(d / "guard.pyc", (st.st_atime + 5, st.st_mtime + 5))


def test_source_fallback_when_no_pyc(hooks):
    rc, err = run(hooks, PUSH)
    assert rc == 2 and "protected branch" in err
    assert run(hooks, OK)[0] == 0


def test_fresh_pyc_used(hooks):
    compile_pyc(hooks)
    # prove the pyc is what runs: a broken source is not executed
    (hooks / "guard.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    st = (hooks / "guard.py").stat()
    os.utime(hooks / "guard.pyc", (st.st_atime + 5, st.st_mtime + 5))
    rc, err = run(hooks, PUSH)
    assert rc == 2 and "protected branch" in err


def test_stale_pyc_falls_back_to_source(hooks):
    compile_pyc(hooks)
    (hooks / "guard.py").write_text("import sys\nsys.stderr.write('src ran')\nsys.exit(2)\n", encoding="utf-8")
    st = (hooks / "guard.pyc").stat()
    os.utime(hooks / "guard.py", (st.st_atime + 5, st.st_mtime + 5))
    rc, err = run(hooks, OK)
    assert rc == 2 and "src ran" in err


def test_corrupt_pyc_falls_back_to_source(hooks):
    (hooks / "guard.pyc").write_bytes(b"junk")
    st = (hooks / "guard.py").stat()
    os.utime(hooks / "guard.pyc", (st.st_atime + 5, st.st_mtime + 5))
    rc, err = run(hooks, PUSH)
    assert rc == 2 and "protected branch" in err
    assert run(hooks, OK)[0] == 0
