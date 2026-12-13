"""Shared test setup."""

from __future__ import annotations

import hashlib
import itertools
import os
import time

import pytest

# Tests must never write to the developer's real job bucket. An AgentCore microVM always sets KR_BUCKET, and
# kiro/kr-remote then puts its *-live files (heartbeat, result, exit code) to S3 through the API, so tests that
# ran there with fake job ids (pt2, job-r10a, ...) showed up in kr status and kr office. It is removed for the
# whole session, not per test: a heartbeat thread can outlive its test and put again after monkeypatch has put
# the variable back. A test that needs a bucket sets KR_BUCKET itself, with a stub client. CI has no KR_BUCKET.
os.environ.pop("KR_BUCKET", None)


@pytest.fixture(autouse=True)
def no_real_bucket(monkeypatch):
    """Also drop a KR_BUCKET that an earlier test or helper set and did not undo."""
    monkeypatch.delenv("KR_BUCKET", raising=False)


@pytest.fixture(autouse=True)
def progress_goes_to_stderr(monkeypatch):
    """Progress lines go to stdout on Windows by default, but most tests read them from stderr.

    Pin the stream so those tests give the same result on every OS. test_platform.py sets or
    removes KR_PROGRESS itself when it checks the per-platform default.
    """
    monkeypatch.setenv("KR_PROGRESS", "stderr")


BROWSER_FILE_PREFIX = "test_office_browser"
MAX_BROWSER_FILES = 3  # more selected browser files than this looks like an all-file run


def browser_guard_message(paths, env) -> str:
    """Return the refusal text when a kr job selected many Chromium test files, else "".

    Only kr jobs set KR_JOB_ID, so CI and developer machines are never affected. Browser tests must
    also be switched on (KR_BROWSER_TESTS), otherwise they skip and cost nothing.
    """
    if not env.get("KR_JOB_ID") or not env.get("KR_BROWSER_TESTS") or env.get("KR_ALLOW_ALL_BROWSER") == "1":
        return ""
    files = {p for p in paths if p.rsplit("/", 1)[-1].startswith(BROWSER_FILE_PREFIX)}
    if len(files) <= MAX_BROWSER_FILES:
        return ""
    return (
        f"{len(files)} Chromium test files selected in a kr job; an all-file run takes about 18 min serially. "
        "Run only the files you touched (pytest tests/test_office_browser_x.py -n 6) or split the work with "
        "`kr shard`. To run them all on purpose, set KR_ALLOW_ALL_BROWSER=1."
    )


# Files whose tests only run kiro/guard/hooks/run-guard.sh in a subprocess (it uses /usr/bin/python3 under
# `env -i`, never the test interpreter), so the 3.10 run would repeat the default run exactly. The launcher
# and fuzz files stay: they run guard.py with sys.executable or in-process.
INTERPRETER_INDEPENDENT_FILES = ("test_guard_hook.py", "test_guard_improvements.py")


def skip_on_old_python(path: str, version_info=None) -> bool:
    """True for a guard-wrapper test file that adds nothing on Python older than 3.11."""
    import sys

    version = tuple(version_info if version_info is not None else sys.version_info[:2])
    return version < (3, 11) and path.replace("\\", "/").rsplit("/", 1)[-1] in INTERPRETER_INDEPENDENT_FILES


@pytest.fixture(autouse=True)
def _isolated_config_dir(monkeypatch, tmp_path_factory):
    """Point KR_CONFIG_DIR at a temp dir: tests used to write the real ~/.kiro-remote/pool.json (fake
    sessions in a warm pool, flaky test_shard failures). Tests that set it themselves run later and win."""
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path_factory.mktemp("kr-config")))


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    import os

    skip = pytest.mark.skip(reason="run-guard.sh runs /usr/bin/python3, not this interpreter; the default run covers it")
    for item in items:
        if skip_on_old_python(str(item.path)):
            item.add_marker(skip)
    message = browser_guard_message([str(i.path) for i in items], os.environ)
    if message:
        raise pytest.UsageError(message)


@pytest.fixture(autouse=True)
def clean_tree_fast_path_off(monkeypatch):
    """kr exec's clean-tree shortcut (commit id, no bundle) reads the real git state of the directory the test
    runs in, so switch it off; tests/test_git_calls.py puts the real function back. Also forget the per-process
    git caches between tests."""
    from kiro_remote import commands, gitlocal

    gitlocal.clear_caches()
    monkeypatch.setattr(commands, "_clean_commit", lambda root, history, find_repo: (None, find_repo()))
    yield
    gitlocal.clear_caches()


@pytest.fixture(autouse=True)
def _restore_signal_handlers():
    """Tests that run the kr-remote job runner in-process leave SIGTERM, SIGINT, SIGHUP and SIGALRM changed (ignored) (the real
    runner exits right after). Children started later would inherit that and survive SIGTERM, so restore them."""
    import signal

    signums = [getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGALRM") if hasattr(signal, name)]
    before = {s: signal.getsignal(s) for s in signums}
    yield
    for s, handler in before.items():
        if signal.getsignal(s) != handler and handler is not None:
            try:
                signal.signal(s, handler)
            except (ValueError, OSError):
                pass


@pytest.fixture(autouse=True)
def _no_leaked_threads():
    """Fail a test that leaves a non-daemon thread running: it keeps the process (and busy loops) alive
    and slows the rest of the suite. Daemon threads are allowed. A thread that is finishing gets a short grace."""
    import threading

    before = set(threading.enumerate())
    yield
    leaked = [t for t in threading.enumerate() if t not in before and t.is_alive() and not t.daemon
              and t is not threading.main_thread()]
    for t in leaked:
        t.join(1.0)
    leaked = [t.name for t in leaked if t.is_alive()]
    assert not leaked, f"test leaked non-daemon thread(s) still running: {leaked}"


@pytest.fixture(autouse=True)
def _reset_module_state():
    """Forget module-level state before and after every test, so no test sees what an earlier one left in the
    same worker: pool holds (each keeps a heartbeat thread), the older-image fallback sets of kr exec, the
    git probe cache and the doctor failure count. aws._sdk_loaded is kept on purpose: it only records that
    boto3 is imported, and resetting it would make the suite slower."""
    from kiro_remote import commands, doctor, gitlocal, pool

    def reset():
        pool.release_hold()
        for cache in (commands._NO_EXEC_RUN, commands._NO_COMMIT_SPEC, commands._NO_PATCH_SPEC, gitlocal._PROBE):
            cache.clear()
        doctor._failures = 0

    reset()
    yield
    reset()


_job_id_counter = itertools.count()


def unique_job_id(later_by: int = 0) -> str:
    """A valid job id (j + 8 digits + - + 6 digits + - + 6 hex) that no other test run shares.

    kiro/kr-remote sweeps every process on the VM whose environment holds KR_JOB_ID=<job> when a job ends, so a
    fixed id in two suites run at once on one VM can kill the other's processes (exit 143). The time gives the
    date and clock parts; the hex part hashes the pid, a per-process counter and the clock in nanoseconds."""
    now = time.gmtime(time.time() + later_by)  # later_by: seconds, for a job that must sort after another
    seed = f"{os.getpid()}-{next(_job_id_counter)}-{time.time_ns()}".encode()
    return time.strftime("j%Y%m%d-%H%M%S", now) + "-" + hashlib.sha256(seed).hexdigest()[:6]
