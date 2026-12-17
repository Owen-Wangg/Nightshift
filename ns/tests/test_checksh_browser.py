"""tools/check.sh office browser step: mapped files, at most 3, -n from the core split, skip with a hint.

Same technique as test_check_sh_behaviour.py: the script runs in a scratch git repository with a fake `uv`.
"""

from __future__ import annotations

import os
import shutil

import pytest
from test_check_sh_behaviour import SCRIPT, git, repo, run_check  # noqa: F401

pytestmark = [
    pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell and a fake uv on PATH"),
    pytest.mark.skipif(not SCRIPT.exists() or shutil.which("bash") is None, reason="needs repo checkout and bash"),
]

STATIC = "ns/src/nightshift/office_static"
SMOKE = ["page", "modules", "header"]
ALL_TESTS = ["page", "modules", "header", "m_hover", "m_phone", "colors", "zoom"]


@pytest.fixture()
def office(repo):  # noqa: F811
    """Scratch repo with the office files and browser test files committed, plus a fake playwright-cli."""
    (repo.root / "ns" / "tests").mkdir(parents=True, exist_ok=True)
    (repo.root / "ns" / "src" / "nightshift" / "office_static").mkdir(parents=True, exist_ok=True)
    for name in ("office.js", "index.html", "m-hover.js", "m-phone.js"):
        (repo.root / STATIC / name).write_bytes(b"//\n")
    (repo.root / "ns" / "src" / "nightshift" / "office.py").write_bytes(b"X = 1\n")
    for t in ALL_TESTS:
        (repo.root / "ns" / "tests" / f"test_office_browser_{t}.py").write_bytes(b"\n")
    git(repo.root, "add", "-A")
    git(repo.root, "commit", "-qm", "office")
    git(repo.root, "update-ref", "refs/remotes/origin/main", "HEAD")
    pw = repo.bin / "playwright-cli"
    pw.write_bytes(b"#!/usr/bin/env bash\nexit 0\n")
    pw.chmod(0o755)
    return repo


def browser_calls(calls):
    return [c for c in calls if "no:cacheprovider" in c]


def touch(office, path):
    (office.root / path).write_bytes(b"// changed\n")


def test_module_js_maps_to_exactly_its_test_file(office):
    touch(office, f"{STATIC}/m-hover.js")
    r, calls = run_check(office)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "pytest-office-browser" in r.stdout and "pass" in r.stdout
    (call,) = browser_calls(calls)
    assert "tests/test_office_browser_m_hover.py" in call
    assert "m_phone" not in call and "page.py" not in call
    assert "-p no:cacheprovider" in call


def test_shared_office_file_runs_the_three_file_smoke_set(office):
    touch(office, f"{STATIC}/office.js")
    r, calls = run_check(office)
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = browser_calls(calls)
    for t in SMOKE:
        assert f"tests/test_office_browser_{t}.py" in call
    assert "NS_ALLOW_ALL_BROWSER" not in call


def test_more_than_three_files_are_capped_and_the_rest_listed(office):
    touch(office, f"{STATIC}/m-hover.js")
    touch(office, f"{STATIC}/m-phone.js")
    touch(office, f"{STATIC}/office.js")  # adds 3 smoke files: 5 wanted, 3 run
    r, calls = run_check(office)
    (call,) = browser_calls(calls)
    assert call.count("tests/test_office_browser_") == 3
    assert "skipped pytest-office-browser-rest: left to CI" in r.stdout
    assert "test_office_browser_modules.py" in r.stdout.split("left to CI")[1] or "header" in r.stdout.split("left to CI")[1]


def test_changed_browser_test_file_runs_itself(office):
    touch(office, "ns/tests/test_office_browser_zoom.py")
    _, calls = run_check(office)
    (call,) = browser_calls(calls)
    assert "tests/test_office_browser_zoom.py" in call


def test_no_office_change_skips_with_reason(office):
    touch(office, "kiro/steering/agent.md")
    r, calls = run_check(office)
    assert "skipped pytest-office-browser: no office file changed" in r.stdout
    assert not browser_calls(calls)


def test_missing_playwright_cli_skips_with_remote_hint(office):
    (office.bin / "playwright-cli").unlink()
    touch(office, f"{STATIC}/m-hover.js")
    r, calls = run_check(office, extra={"PATH": f"{office.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "skipped pytest-office-browser: playwright-cli not installed" in r.stdout
    assert 'ns exec "cd ns && NS_BROWSER_TESTS=1 uv run pytest' in r.stdout
    assert "tests/test_office_browser_m_hover.py" in r.stdout
    assert not [c for c in calls if "test_office_browser" in c]


def test_all_never_runs_browser_tests(office):
    r, calls = run_check(office, "--all")
    assert "skipped pytest-office-browser" in r.stdout
    assert not [c for c in calls if "test_office_browser" in c]


@pytest.mark.parametrize(("cores", "expected"), [("8", "-n 3"), ("16", "-n 3"), ("2", "-n 1")])
def test_workers_come_from_core_split_and_file_count(office, cores, expected):
    nproc = office.bin / "nproc"
    nproc.write_bytes(f"#!/usr/bin/env bash\necho {cores}\n".encode())
    nproc.chmod(0o755)
    touch(office, f"{STATIC}/office.js")  # 3 files, and default pytest runs too: share is cores * 5 / 8
    _, calls = run_check(office)
    (call,) = browser_calls(calls)
    assert f"{expected} " in f"{call} ", call


def test_single_file_gets_one_worker_and_override_applies(office):
    touch(office, f"{STATIC}/m-hover.js")
    _, calls = run_check(office)
    assert "-n 1 " in browser_calls(calls)[0] + " "
    office.log.unlink()
    _, calls = run_check(office, extra={"NS_CHECK_NBROWSER": "4"})
    assert "-n 4 " in browser_calls(calls)[0] + " "
