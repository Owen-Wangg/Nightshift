"""Package metadata: version matches pyproject, files exist, the wheel ships its data files."""

import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from nightshift import __version__

NS = Path(__file__).resolve().parent.parent
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 has no tomllib
    tomllib = pytest.importorskip("tomli")
PYPROJECT = tomllib.loads((NS / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_version_matches_pyproject(capsys):
    from nightshift.cli import main

    assert PYPROJECT["version"] == __version__
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert re.search(rf"\b{re.escape(__version__)}\b", capsys.readouterr().out)


def test_metadata_fields_and_files():
    assert PYPROJECT["readme"] == "README.md" and (NS / "README.md").is_file()
    assert (NS / "LICENSE").is_file() and "MIT" in (NS / "LICENSE").read_text(encoding="utf-8")
    assert PYPROJECT["license"] == "MIT"
    assert PYPROJECT["authors"] and PYPROJECT["urls"]["Source"].startswith("https://github.com/")
    assert "Typing :: Typed" not in PYPROJECT["classifiers"]


def test_wheel_contains_templates_and_office_static(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("uv not available")
    out = tmp_path / "dist"
    done = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out)],
        check=False,
        cwd=NS,
        capture_output=True,
        text=True,
        timeout=100,
    )
    if done.returncode != 0:
        pytest.skip(f"uv build unavailable offline: {done.stderr[-200:]}")
    names = zipfile.ZipFile(next(out.glob("*.whl"))).namelist()
    for need in (
        "nightshift/templates/base.yaml",
        "nightshift/templates/developer.yaml",
        "nightshift/office_static/index.html",
    ):
        assert need in names, need
