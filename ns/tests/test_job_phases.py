"""Phase timing of a job: ns-remote's PhaseTimer and result.json phases, run.sh's NS_PHASE_FILE lines."""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
import test_runtime

ns_remote = test_runtime.ns_remote  # the fixture that loads kiro/ns-remote
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="ns-remote runs on Linux")

RUN_SH = Path(__file__).resolve().parents[2] / "kiro" / "run.sh"
JOB = "j20261211-120000-abcdef"


@linux_only
def test_timer_records_seconds_since_start(ns_remote):
    timer = ns_remote.PhaseTimer()
    timer.mark("accepted")
    timer.mark("worktree")
    assert 0 <= timer.marks["accepted"] <= timer.marks["worktree"] < 5
    assert all(isinstance(v, float) for v in timer.marks.values())


@linux_only
def test_merge_file_converts_epoch_ms_and_skips_bad_lines(ns_remote, tmp_path):
    timer = ns_remote.PhaseTimer()
    timer.wall0 = 1000.0
    path = tmp_path / "phases"
    path.write_text("start 1001500\nexec 1004000\nbroken\nfoo notanumber\nBad-Name 1\nstart2 1002000 extra\n")
    timer.merge_file(path)
    assert timer.marks == {"sh_start": 1.5, "sh_exec": 4.0}


@linux_only
def test_merge_file_without_the_file_adds_nothing(ns_remote, tmp_path):
    timer = ns_remote.PhaseTimer()
    timer.merge_file(tmp_path / "missing")  # an older image's run.sh writes no file
    assert timer.marks == {}


@linux_only
def test_summary_line(ns_remote):
    timer = ns_remote.PhaseTimer()
    timer.marks = {"accepted": 0.0, "worktree": 2.1, "engine_start": 2.2, "sh_exec": 5.6, "engine_end": 13.0,
                   "conversation_save": 18.2}
    assert timer.summary() == "prepare 2.1s, boot 3.4s, engine 7.4s, finish 5.2s"


@linux_only
def test_summary_without_run_sh_stamps_leaves_boot_out(ns_remote):
    timer = ns_remote.PhaseTimer()
    timer.marks = {"accepted": 0.0, "worktree": 1.0, "engine_start": 1.0, "engine_end": 4.0, "conversation_save": 5.0}
    assert timer.summary() == "prepare 1.0s, engine 3.0s, finish 1.0s"


@linux_only
def test_save_results_writes_numeric_phases_and_the_timing_line(ns_remote, tmp_path):
    d = tmp_path / "jobs" / JOB
    d.mkdir(parents=True)
    ns_remote._phases = ns_remote.PhaseTimer()
    ns_remote._phases.mark("accepted")
    ns_remote._phases.mark("worktree")
    ns_remote._phases.mark("engine_start")
    (d / "phases").write_text(f"start {int(time.time() * 1000)}\nexec {int(time.time() * 1000)}\n")
    ns_remote._phases.mark("engine_end")
    logged: list = []
    try:
        ns_remote._save_results(d, JOB, {"mode": "run"}, None, "", None, 0, time.time(), logged.append, None, None)
        record = json.loads((d / "result.json").read_text())
        phases = record["phases"]
        assert {"accepted", "worktree", "engine_end", "sh_start", "sh_exec"} <= set(phases)
        assert all(isinstance(v, float) and v >= 0 for v in phases.values())
        assert any(re.fullmatch(r"timing: prepare \d+\.\ds, boot \d+\.\ds, engine \d+\.\ds, finish \d+\.\ds", m)
                   for m in logged)
        ns_remote.phase_mark("final_puts")
        ns_remote.finish_phases(d, logged.append)
        final = json.loads((d / "result.json").read_text())
        assert {"conversation_save", "final_puts", "end"} <= set(final["phases"])
        assert final["status"] == record["status"] and final["exit_code"] == 0  # the rest is untouched
    finally:
        ns_remote._phases = None


@linux_only
def test_without_a_timer_result_json_has_no_phases(ns_remote, tmp_path):
    d = tmp_path / "jobs" / JOB
    d.mkdir(parents=True)
    ns_remote._phases = None
    logged: list = []
    ns_remote._save_results(d, JOB, {"mode": "run"}, None, "", None, 0, time.time(), logged.append, None, None)
    assert "phases" not in json.loads((d / "result.json").read_text())
    assert not any(m.startswith("timing:") for m in logged)
    ns_remote.finish_phases(d, logged.append)  # no timer: nothing happens


@linux_only
def test_finish_phases_ignores_a_result_without_phases(ns_remote, tmp_path):
    d = tmp_path / "jobs" / JOB
    d.mkdir(parents=True)
    (d / "result.json").write_text('{"status": "skipped"}')
    ns_remote._phases = ns_remote.PhaseTimer()
    try:
        ns_remote.finish_phases(d, lambda m: None)
    finally:
        ns_remote._phases = None
    assert json.loads((d / "result.json").read_text()) == {"status": "skipped"}


def _run_sh(body: str, env_extra: dict[str, str]):
    script = f'source "{RUN_SH}"\n{body}\n'
    env = {"PATH": os.environ["PATH"], "HOME": str(Path(env_extra.get("NS_TEST_HOME", "/tmp"))), "NS_RUN_SH_LIB": "1",
           "AWS_REGION": "us-west-2", **env_extra}
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, check=False)


@pytest.mark.skipif(sys.platform == "win32", reason="runs bash")
@linux_only  # run.sh runs only on the Linux microVM; BSD date (macOS) has no %3N
def test_run_sh_appends_name_and_epoch_ms(tmp_path):
    phase_file = tmp_path / "phases"
    before = int(time.time() * 1000)
    result = _run_sh("ns_phase one; ns_phase two", {"NS_PHASE_FILE": str(phase_file), "NS_TEST_HOME": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    lines = phase_file.read_text().splitlines()
    assert [line.split()[0] for line in lines] == ["start", "env_loaded", "one", "two"]
    stamps = [int(line.split()[1]) for line in lines]
    # Separate date calls read the wall clock, which a CI runner can step back a little (seen: 0.7 s).
    assert all(b >= a - 2000 for a, b in itertools.pairwise(stamps))
    assert before - 2000 <= stamps[0] <= int(time.time() * 1000) + 2000


@pytest.mark.skipif(sys.platform == "win32", reason="runs bash")
def test_run_sh_without_a_phase_file_writes_nothing_and_succeeds(tmp_path):
    result = _run_sh("ns_phase one; echo ok", {"NS_TEST_HOME": str(tmp_path)})
    assert result.returncode == 0 and result.stdout == "ok\n"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="runs bash")
def test_run_sh_survives_an_unwritable_phase_file(tmp_path):
    bad = tmp_path / "no-such-dir" / "phases"
    result = _run_sh("ns_phase one; echo ok", {"NS_PHASE_FILE": str(bad), "NS_TEST_HOME": str(tmp_path)})
    assert result.returncode == 0 and "ok" in result.stdout
