"""test-guard.sh builds its JSON in bash and runs cases in parallel; the bash escaper must match json.dumps."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "kiro" / "guard" / "test-guard.sh"

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None,
    reason="test-guard.sh needs Linux and bash",
)

SAMPLES = [
    "git push origin main",
    'echo "it\'s" \\ back\\slash',
    "line1\nline2\ttab\rcr",
    "ctrl \x01 and \x1b[0m",
    "unicode é 日本",
    "$HOME `x` $(y) {a,b}",
    "",
]


def _bash_json(value: str) -> str:
    # extract only the json_str function so the script itself is not run
    src = SCRIPT.read_text(encoding="utf-8")
    start = src.index("json_str() {")
    end = src.index("\n}\n", start) + 3
    code = src[start:end] + '\njson_str "$1"; printf %s "$REPLY"\n'
    out = subprocess.run(["bash", "-c", code, "_", value], capture_output=True, text=True, check=True)
    return out.stdout


@pytest.mark.parametrize("value", SAMPLES)
def test_json_str_matches_json_dumps(value):
    assert json.loads(_bash_json(value)) == value


def test_script_runs_cases_in_a_pool_and_keeps_summary_line():
    src = SCRIPT.read_text(encoding="utf-8")
    assert "xargs -P" in src
    assert 'echo "---- $PASS passed, $FAIL failed, $SKIPPED skipped"' in src
    assert src.rstrip().endswith('[ "$FAIL" = 0 ]')
