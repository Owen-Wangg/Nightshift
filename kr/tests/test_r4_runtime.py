"""r4 runtime: stale job markers, the final-log size, exec slot sweep, run.sh flags and phase file, agent.md rules."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import secrets
import sys
from pathlib import Path

import pytest
import test_claude_runtime as tcr

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "kiro" / "kr-remote"
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on the Linux VM")
posix_only = tcr.posix_only
DAY = 24 * 3600


def load(tmp_path: Path):
    name = "kr_remote_r4_" + secrets.token_hex(4)  # unique: no shared module state between tests
    loader = importlib.machinery.SourceFileLoader(name, str(SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.WORK_ROOT = tmp_path / "work"
    return mod


def _mark(directory: Path, name: str, age: float, now: float) -> None:
    directory.mkdir(exist_ok=True)
    marker = directory / name
    marker.touch()
    os.utime(marker, (now - age, now - age))


# ------------------------------------------------------------------ running_jobs


@linux_only
def test_stale_markers_of_dead_jobs_do_not_cut_the_workers(tmp_path, monkeypatch):
    mod = load(tmp_path)
    now = 2_000_000_000.0
    monkeypatch.setattr(mod, "job_state", lambda job_id: "stopped")
    for name in ("a", "b", "c"):
        _mark(tmp_path / "m", name, 23 * 3600, now)
    assert mod.running_jobs(tmp_path / "m", now) == 1
    assert mod.xdist_workers(8, mod.running_jobs(tmp_path / "m", now)) == 8


@linux_only
def test_a_long_running_live_job_still_counts_and_a_finished_one_does_not(tmp_path, monkeypatch):
    mod = load(tmp_path)
    now = 2_000_000_000.0
    states = {"live": "running", "done": "finished:0", "young-done": "finished:0", "young": "stopped"}
    monkeypatch.setattr(mod, "job_state", lambda job_id: states[job_id])
    _mark(tmp_path / "m", "live", 23 * 3600, now)  # a day-long job: its heartbeat is fresh
    _mark(tmp_path / "m", "done", 3600, now)
    _mark(tmp_path / "m", "young-done", 10, now)
    _mark(tmp_path / "m", "young", 60, now)  # a job that is just starting
    assert mod.running_jobs(tmp_path / "m", now) == 2


# ------------------------------------------------------------------ output-final.log size


class FakeS3:
    def __init__(self):
        self.puts = []

    def put_object(self, **kw):
        self.puts.append(kw)


def _put_final(mod, monkeypatch, tmp_path, log: bytes, limit=None):
    monkeypatch.setenv("KR_DEVELOPER", "dev1")
    monkeypatch.setenv("KR_BUCKET", "bkt")
    if limit is not None:
        monkeypatch.setattr(mod, "OUTPUT_FINAL_MAX_BYTES", limit)
    fake = FakeS3()
    monkeypatch.setattr(mod, "s3_client", lambda: fake)
    monkeypatch.setattr(mod, "job_dir", lambda job_id: tmp_path)
    (tmp_path / "output.log").write_bytes(log)
    assert mod.put_output_final_live("j20261212-000000-r4a001") is True
    return fake.puts[0]


@linux_only
def test_a_scrubbed_whole_log_does_not_look_capped(tmp_path, monkeypatch):
    mod = load(tmp_path)
    token = "ghp_" + "A" * 36
    log = f"start\ntoken {token}\n[kr] finished with exit code 0\n".encode()
    put = _put_final(mod, monkeypatch, tmp_path, log)
    assert len(put["Body"]) < len(log) and token.encode() not in put["Body"]  # the scrub shrank it
    assert put["Metadata"]["log-size"] == str(len(put["Body"]))


@linux_only
def test_a_capped_log_keeps_the_raw_size(tmp_path, monkeypatch):
    mod = load(tmp_path)
    put = _put_final(mod, monkeypatch, tmp_path, b"x" * 25, limit=10)
    assert put["Body"] == b"x" * 10 and put["Metadata"]["log-size"] == "25"


# ------------------------------------------------------------------ exec slot sweep


def _slot(mod, name: str, age: float, now: float) -> Path:
    slot = mod.WORK_ROOT / name
    slot.mkdir(parents=True)
    (slot / "file").write_text("x", encoding="utf-8")
    lock = Path(str(slot) + ".lock")
    lock.write_text("", encoding="utf-8")
    for path in (slot, lock):
        os.utime(path, (now - age, now - age))
    return slot


@linux_only
def test_sweep_removes_old_unlocked_slots_but_never_slot_0(tmp_path):
    import fcntl

    mod = load(tmp_path)
    now = 2_000_000_000.0
    base = "exec-o__r"
    zero = _slot(mod, base, 3 * DAY, now)
    old = _slot(mod, base + "~1", 2 * DAY, now)
    held = _slot(mod, base + "~2", 2 * DAY, now)
    fresh = _slot(mod, base + "~3", 3600, now)
    job = mod.WORK_ROOT / "j20261212-000000-r4a002"
    job.mkdir()
    os.utime(job, (now - 9 * DAY, now - 9 * DAY))
    with open(str(held) + ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # a running job holds this slot
        assert mod.prune_exec_slots(DAY, now) == 1
    assert not old.exists()
    assert zero.exists() and held.exists() and fresh.exists() and job.exists()
    assert mod.prune_exec_slots(DAY, now) == 1  # the lock is free now
    assert not held.exists() and zero.exists()


@linux_only
def test_housekeeping_runs_the_slot_sweep():
    text = SCRIPT.read_text(encoding="utf-8")
    body = text[text.index("def housekeeping()"):]
    assert "prune_exec_slots()" in body[: body.index("def spawn_housekeeping")]


# ------------------------------------------------------------------ run.sh


def _help(*flags: str) -> str:
    listing = "".join(f'  echo "  {flag}  text"\n' for flag in flags)
    return f'if [ "$1" = --help ]; then\n{listing}  exit 0\nfi\n'


NEW = ("--exclude-dynamic-system-prompt-sections", "--system-prompt-snapshot <mode>")


@posix_only
def test_run_sh_adds_the_cache_flag_when_claude_lists_it(tmp_path):
    run = tcr._launcher(tmp_path, _help(*NEW) + 'echo "claude: $*"\n')
    out = run("--engine", "claude", "chat", "x").stdout
    assert "--exclude-dynamic-system-prompt-sections -p --output-format" in out
    assert "--system-prompt-snapshot" not in out  # only on resume


@posix_only
def test_run_sh_resume_does_not_keep_the_old_steering(tmp_path):
    run = tcr._launcher(tmp_path, _help(*NEW) + 'echo "claude: $*"\n')
    out = run("--engine", "claude", "resume", "go").stdout
    assert "--continue --exclude-dynamic-system-prompt-sections --system-prompt-snapshot off -p" in out


@posix_only
def test_run_sh_leaves_both_flags_out_on_an_old_claude(tmp_path):
    run = tcr._launcher(tmp_path, _help("--model <model>") + 'echo "claude: $*"\n')
    for action in ("chat", "resume"):
        result = run("--engine", "claude", action, "x")
        assert result.returncode == 0, result.stderr
        assert "claude: " in result.stdout
        assert "exclude-dynamic" not in result.stdout and "snapshot" not in result.stdout


@posix_only
def test_run_sh_hides_the_phase_file_from_the_agent(tmp_path):
    phases = tmp_path / "phases"
    run = tcr._launcher(tmp_path, 'echo "phase-file=${KR_PHASE_FILE-unset}"\n')
    result = run("--engine", "claude", "chat", "x", KR_PHASE_FILE=str(phases))
    assert result.returncode == 0, result.stderr
    assert "phase-file=unset" in result.stdout  # a nested run.sh would append stamps to the job's file
    names = [line.split()[0] for line in phases.read_text(encoding="utf-8").splitlines()]
    assert names[0] == "start" and names[-1] == "exec"


def test_run_sh_kiro_exec_hides_the_phase_file_too():
    text = (ROOT / "kiro" / "run.sh").read_text(encoding="utf-8")
    assert "kiro_exec() { kr_phase exec; unset KR_PHASE_FILE; exec env" in text


# ------------------------------------------------------------------ agent.md


def test_agent_md_batches_the_first_reads_and_the_push_and_keeps_the_guard_rule():
    text = (ROOT / "kiro" / "steering" / "agent.md").read_text(encoding="utf-8")
    assert "read everything you need in one Bash call" in text
    assert "git push -u origin <branch> && git ls-remote --heads origin <branch>" in text
    assert "do not try another route to the same effect (a different command, a script, another tool, a sub-agent)" in text
