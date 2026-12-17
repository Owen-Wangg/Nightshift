"""result.json records engine, model and usage (cost, turns, duration) read from the job log."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
import types

import pytest
from test_runtime import SCRIPT

ONE = "[claude] session started (model m)\nhello\n[claude] result: success, 3 turns, 1200 ms, 0.25 usd\n"
RETRY = (
    "[claude] result: error, 1 turns, 300 ms, 0.5 usd\n[ns] throttled, retrying\n"
    "[claude] result: success, 4 turns, 2000 ms, 1.125 usd\n"
)
NO_RESULT = "[tool] Bash: ls\nsomething\n"
UNKNOWN = {"cost_usd": None, "cost_source": "unknown", "turns": None, "duration_ms": None}


@pytest.fixture(name="ns_remote")
def load(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", sys.modules.get("fcntl") or types.ModuleType("fcntl"))
    monkeypatch.setenv("NS_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("NS_WORK_ROOT", str(tmp_path / "work"))
    loader = importlib.machinery.SourceFileLoader("ns_remote_usage", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def _usage(module, tmp_path, text, engine):
    log = tmp_path / "output.log"
    log.write_text(text)
    return module.job_usage(log, engine)


def test_single_result_line(ns_remote, tmp_path):
    assert _usage(ns_remote, tmp_path, ONE, "claude") == {
        "cost_usd": 0.25, "cost_source": "reported", "turns": 3, "duration_ms": 1200}


def test_retry_sums_all_result_lines(ns_remote, tmp_path):
    assert _usage(ns_remote, tmp_path, RETRY, "claude") == {
        "cost_usd": 1.625, "cost_source": "reported", "turns": 5, "duration_ms": 2300}


def test_kiro_job_is_unknown_even_with_a_result_like_line(ns_remote, tmp_path):
    assert _usage(ns_remote, tmp_path, ONE, "kiro") == UNKNOWN


def test_no_result_line_is_unknown_not_zero(ns_remote, tmp_path):
    assert _usage(ns_remote, tmp_path, NO_RESULT, "claude") == UNKNOWN


def test_result_line_without_cost_keeps_cost_unknown(ns_remote, tmp_path):
    out = _usage(ns_remote, tmp_path, "[claude] result: success, 2 turns\n", "claude")
    assert out == {"cost_usd": None, "cost_source": "unknown", "turns": 2, "duration_ms": None}


def test_missing_log_is_unknown(ns_remote, tmp_path):
    assert ns_remote.job_usage(tmp_path / "nope.log", "claude") == UNKNOWN


def test_filter_line_format_matches_the_parser(ns_remote, tmp_path):
    event = '{"type": "result", "subtype": "success", "num_turns": 7, "duration_ms": 900, "total_cost_usd": 0.5}'
    out = subprocess.run([sys.executable, str(SCRIPT.parent / "claude" / "ns-claude-log")],
                         input=event, capture_output=True, text=True, check=True).stdout
    assert out.splitlines()[0] == "[claude] result: success, 7 turns, 900 ms, 0.5 usd"
    assert _usage(ns_remote, tmp_path, out, "claude")["turns"] == 7
