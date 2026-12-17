"""The README's derivable numbers must match the repository (test files, tests, commands, CI jobs).

A claim is "N" (exact) or "N+" / "N,NNN+" (rounded down: the real count is at least N and less than
25% above it, so a rounded figure does not need an edit on every pull request). A README that makes
none of these claims passes; the parsers are exercised on samples so that the test is not vacuous.
"""

import contextlib
import io
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from nightshift.cli import main

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
WORDS = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"])}
NUM = r"(\d[\d,]*)(\+?)|(" + "|".join(WORDS) + r")"


def claims(text: str, noun: str) -> list[tuple[int, bool]]:
    """Return (value, rounded) for every "<number>[+] <noun>" in text."""
    found = []
    for m in re.finditer(rf"\b(?:{NUM})\s+{noun}\b", text, flags=re.IGNORECASE):
        if m.group(3):
            found.append((WORDS[m.group(3).lower()], False))
        else:
            found.append((int(m.group(1).replace(",", "")), m.group(2) == "+"))
    return found


def check(claim: tuple[int, bool], actual: int) -> bool:
    value, rounded = claim
    return value <= actual < value * 1.25 if rounded else value == actual


def _cli_commands() -> int:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        main(["--help"])
    lines = out.getvalue().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("positional"))
    stop = next(i for i, ln in enumerate(lines) if ln.startswith("options"))
    return sum(1 for ln in lines[start + 1:stop] if re.match(r"    [a-z]", ln))


def _ci_jobs() -> int:
    return len(yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"])


def _test_files() -> int:
    return len(list((ROOT / "ns" / "tests").glob("test_*.py")))


def _tests_collected() -> int:
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-n0", "-p", "no:cacheprovider"],
                       cwd=ROOT / "ns", capture_output=True, text=True, timeout=300, check=False)
    m = re.search(r"^(\d+) tests? collected", r.stdout, flags=re.MULTILINE)
    assert m, r.stdout[-500:] + r.stderr[-500:]
    return int(m.group(1))


NOUNS = {
    "test files": _test_files,
    "(?:CLI )?commands": _cli_commands,
    "CI jobs": _ci_jobs,
    "tests": _tests_collected,
}


def test_claim_parser_samples() -> None:
    assert claims("5,205 tests and 222 test files", "tests") == [(5205, False)]
    assert claims("5,000+ tests", "tests") == [(5000, True)]
    assert claims("six CI jobs, 29 commands", "CI jobs") == [(6, False)]
    assert claims("no numbers here", "tests") == []
    assert check((5000, True), 5205) and not check((5000, True), 6500) and not check((5000, True), 4999)
    assert check((29, False), 29) and not check((29, False), 30)


def test_derivable_counts_are_positive() -> None:
    assert _test_files() > 100
    assert _cli_commands() > 20
    assert _ci_jobs() >= 1


@pytest.mark.parametrize("noun", list(NOUNS))
def test_readme_numbers_match_repository(noun: str) -> None:
    found = claims(README.read_text(encoding="utf-8"), noun)
    if not found:
        return
    actual = NOUNS[noun]()
    for claim in found:
        assert check(claim, actual), f"README says {claim} for {noun!r}; the repository has {actual}"
