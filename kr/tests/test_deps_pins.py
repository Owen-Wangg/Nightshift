"""ci/pyproject.toml pins and ci/uv.lock must agree (a stale lock fails `uv run --frozen`)."""

import re
from pathlib import Path

CI = Path(__file__).resolve().parents[2] / "ci"


def test_ci_pins_match_lock():
    lock = (CI / "uv.lock").read_text(encoding="utf-8")
    pins = re.findall(r'"([A-Za-z0-9_.-]+)==([^"]+)"', (CI / "pyproject.toml").read_text(encoding="utf-8"))
    assert pins
    for name, version in pins:
        assert re.search(rf'name = "{re.escape(name)}"\nversion = "{re.escape(version)}"', lock), name


def test_lock_has_patched_opentelemetry_api():
    lock = (CI / "uv.lock").read_text(encoding="utf-8")
    m = re.search(r'name = "opentelemetry-api"\nversion = "(\d+)\.(\d+)', lock)
    assert m
    assert (int(m[1]), int(m[2])) >= (1, 45)
