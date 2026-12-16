"""The claude engine in the VM: kiro/claude/kr-claude-log, kiro/run.sh --engine, kiro/kr-remote engine handling."""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
import test_runtime
from conftest import unique_job_id

# Unique per process: kr-remote sweeps processes by KR_JOB_ID, so a fixed id could kill another run's job.
JOB_1 = unique_job_id()
JOB_2 = unique_job_id()
JOB_3 = unique_job_id()
JOB_4 = unique_job_id()
JOB_5 = unique_job_id()
JOB_6 = unique_job_id()


KIRO = Path(__file__).resolve().parents[2] / "kiro"
RUN_SH = KIRO / "run.sh"
LOG_FILTER = KIRO / "claude" / "kr-claude-log"
kr_remote = test_runtime.kr_remote  # the fixture that loads kiro/kr-remote

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc; kr-remote runs on Linux")
posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None, reason="needs bash on a POSIX system"
)

SONNET = "us.anthropic.claude-sonnet-5-5"
HAIKU = "us.anthropic.claude-haiku-5-5"
OPUS = "us.anthropic.claude-opus-5-5"

# Shapes taken from the Claude Code headless documentation (--output-format stream-json --verbose).
SAMPLE = [
    {"type": "system", "subtype": "init", "session_id": "9f1c2d3e-0000-4000-8000-123456789abc", "model": SONNET,
     "tools": ["Bash", "Read"], "cwd": "/work/x"},
    {"type": "assistant", "session_id": "9f1c2d3e-0000-4000-8000-123456789abc",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "I will list the files."},
                                                   {"type": "tool_use", "id": "t1", "name": "Bash",
                                                    "input": {"command": "ls -la\n  /tmp"}}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "total 0", "is_error": False}]}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t2", "name": "Task", "input": {"description": "explore", "prompt": "x"}}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t3", "is_error": True,
         "content": "PreToolUse:Bash hook blocking error: kr-guard BLOCKED: git push to main\nHint: push your branch"}]}},
    {"type": "rate_limit_event", "whatever": 1},
    {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "All done."}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "All done.", "num_turns": 3,
     "duration_ms": 1234, "total_cost_usd": 0.01, "session_id": "9f1c2d3e-0000-4000-8000-123456789abc"},
]


def _filter(lines, tmp_path, session=True):
    env = dict(os.environ)
    env.pop("KR_CLAUDE_SESSION_FILE", None)
    if session:
        env["KR_CLAUDE_SESSION_FILE"] = str(tmp_path / "claude-session-id")
    text = "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n"
    return subprocess.run([sys.executable, str(LOG_FILTER)], input=text, capture_output=True, text=True, env=env,
                          check=False)


def test_log_filter_prints_text_tools_and_the_result(tmp_path):
    result = _filter(SAMPLE, tmp_path)
    assert result.returncode == 0, result.stderr
    out = result.stdout.splitlines()
    assert "I will list the files." in out
    assert "[tool] Bash: ls -la /tmp" in out  # one line, whitespace squeezed
    assert "[tool] Sub-agent: explore" in out
    assert any(line.startswith("[claude] result: success") and "3 turns" in line for line in out)
    assert out.count("All done.") == 1  # the result text repeats the last message: printed once
    assert (tmp_path / "claude-session-id").read_text() == "9f1c2d3e-0000-4000-8000-123456789abc"


def test_log_filter_says_error_when_the_api_call_failed(tmp_path):
    # Seen live: an AccessDenied from Bedrock arrives as subtype "success" with is_error true.
    event = {"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "result": "API Error: 403"}
    out = _filter([event], tmp_path).stdout.splitlines()
    assert any(line.startswith("[claude] result: error,") for line in out)
    assert not any("success" in line for line in out)


def test_log_filter_output_is_counted_like_kiro_output(tmp_path, kr_remote):
    log = tmp_path / "output.log"
    log.write_text(_filter(SAMPLE, tmp_path).stdout)
    counts = kr_remote.log_counts(log)
    assert counts["tools"] == 1 and counts["subagents"] == 1 and counts["blocked"] == 1
    assert counts["guard"][0]["hint"] == "Hint: push your branch" or "push your branch" in counts["guard"][0]["hint"]


def test_log_filter_survives_unknown_and_broken_input(tmp_path):
    lines = ["not json at all", "[1, 2]", "{broken", {"type": "brand_new", "x": {}},
             {"type": "assistant", "message": "text"}, {"type": "assistant", "message": {"content": [1, None, {}]}},
             {"type": "assistant", "message": {"content": [{"type": "tool_use"}]}},
             {"type": "user", "message": {"content": [{"type": "tool_result", "content": None}]}},
             {"type": "result"}, {"type": "system", "session_id": 5}]
    result = _filter(lines, tmp_path)
    assert result.returncode == 0
    assert "not json at all" in result.stdout and "{broken" in result.stdout
    assert "[tool] unknown" in result.stdout
    assert "Traceback" not in result.stderr


def test_log_filter_works_without_a_session_file(tmp_path):
    assert _filter(SAMPLE, tmp_path, session=False).returncode == 0
    assert not (tmp_path / "claude-session-id").exists()


def test_log_filter_redacts_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("KIRO_API_KEY", "kiro-key-value-12345")
    monkeypatch.setenv("GITHUB_TOKEN", "tokvalue_Zq9Zq9Zq9")
    leaks = ["AKIAABCDEFGHIJKLMNOP", "ASIAABCDEFGHIJKLMNOP", "ghp_" + "a" * 36, "github_pat_" + "B" * 40,
             "kiro-key-value-12345", "tokvalue_Zq9Zq9Zq9", "AWS_SESSION_TOKEN=" + "Fw0" * 20]
    event = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x " + " ".join(leaks)},
             {"type": "tool_use", "name": "Bash", "input": {"command": "echo " + leaks[2]}}]}}
    out = _filter([event, "plain " + leaks[0]], tmp_path).stdout
    for leak in leaks:
        assert leak.split("=")[-1] not in out
    assert "[redacted]" in out and "[tool] Bash: echo" in out


# ── run.sh ──────────────────────────────────────────────────


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _launcher(tmp_path: Path, claude_body: str = 'echo "claude: $*"\n'):
    """A copy of run.sh with fakes: claude, kr-claude-log (cat), the guard and settings files, steering."""
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    _script(fakes / "claude", claude_body)
    _script(fakes / "kiro-cli", 'echo "kiro-cli: $*"\n')
    python = _script(fakes / "py", "exit 1\n")  # the Kiro key fetch must never run for claude
    _script(fakes / "curl", "cat >/dev/null\nprintf 'HTTP/2 200 \\r\\n\\r\\n'\n")
    helper = _script(fakes / "helper", "cat >/dev/null\nprintf 'username=x\\npassword=ghp_x\\n'\n")
    logger = _script(fakes / "kr-claude-log", "cat\n")
    guard = tmp_path / "guard" / "hooks"
    guard.mkdir(parents=True)
    _script(guard / "run-guard.sh", "exit 0\n")
    settings = tmp_path / "managed-settings.json"
    settings.write_text("{}")
    steering = tmp_path / "steering"
    steering.mkdir()
    (steering / "agent.md").write_text("---\ninclusion: always\n---\n\n# Agent rules\nALWAYS-ON\n")
    (steering / "team-docs.md").write_text("---\ninclusion: manual\n---\nMANUAL-ONLY\n")
    (steering / "team-react.md").write_text("---\ninclusion: fileMatch\n---\nFILEMATCH-ONLY\n")
    text = RUN_SH.read_text(encoding="utf-8").replace("/opt/kr/bin/python", str(python))
    for old, new in (("/app/git-credential-tokenvault", helper), ("/opt/kr/claude/kr-claude-log", logger),
                     ("/opt/kr/guard", tmp_path / "guard"), ("/etc/claude-code/managed-settings.json", settings),
                     ('KR_STEERING_DIR="$HOME/.kiro/steering"', f'KR_STEERING_DIR="{steering}"')):
        assert old in text
        text = text.replace(old, str(new))
    script = tmp_path / "run-under-test.sh"
    script.write_text(text, encoding="utf-8", newline="\n")
    work = tmp_path / "work"
    work.mkdir()
    base_env = {"PATH": f"{fakes}{os.pathsep}{os.environ['PATH']}", "KIRO_WORKDIR": str(work),
                "AWS_REGION": "us-west-2", "GITHUB_USERNAME": "u", "KIRO_API_KEY": "must-not-leak"}

    def run(*args: str, **extra):
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, check=False,
                              env=dict(base_env, **extra), stdin=subprocess.DEVNULL, timeout=60)

    run.script, run.base_env = script, base_env
    return run


@posix_only
def test_run_sh_claude_chat_builds_the_contract_command(tmp_path):
    run = _launcher(tmp_path, 'echo "claude: $*"\nenv | grep -E "^(ANTHROPIC|CLAUDE_CODE|AWS_REGION|DISABLE_|KIRO_API)" | sort\n')
    result = run("--engine", "claude", "chat", "fix", "the", "bug")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "claude: -p --output-format stream-json --verbose --permission-mode bypassPermissions" in out
    assert next(line for line in out.splitlines() if line.startswith("claude:")).endswith("--max-turns 200 -- fix the bug")
    assert "--setting-sources user --strict-mcp-config --max-budget-usd 20 " in out
    assert f"--model {SONNET}" in out and "--append-system-prompt-file" in out
    for line in (f"ANTHROPIC_MODEL={SONNET}", f"ANTHROPIC_DEFAULT_HAIKU_MODEL={HAIKU}",
                 f"ANTHROPIC_DEFAULT_SONNET_MODEL={SONNET}", f"ANTHROPIC_DEFAULT_OPUS_MODEL={OPUS}",
                 "CLAUDE_CODE_USE_BEDROCK=1", "AWS_REGION=ca-central-1", "DISABLE_TELEMETRY=1",
                 "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1", "DISABLE_AUTOUPDATER=1", "DISABLE_ERROR_REPORTING=1"):
        assert line in out.splitlines(), line
    assert "KIRO_API_KEY" not in out  # not exported to claude
    assert "Fetching KIRO_API_KEY" not in out and "kiro-cli:" not in out


@posix_only
@pytest.mark.parametrize("alias,full", [("sonnet", SONNET), ("haiku", HAIKU), ("opus", OPUS), (SONNET, SONNET),
                                        (HAIKU, HAIKU), (OPUS, OPUS)])
def test_run_sh_claude_maps_model_aliases(tmp_path, alias, full):
    run = _launcher(tmp_path, 'echo "model=$ANTHROPIC_MODEL"\n')
    assert f"model={full}" in run("--engine", "claude", "--model", alias, "chat", "x").stdout
    assert f"model={full}" in run("--model", alias, "--engine=claude", "chat", "x").stdout  # order is free


@posix_only
@pytest.mark.parametrize("model", ["global.anthropic.claude-sonnet-5-5", "gpt-5", "ca.anthropic.claude-sonnet-5-5",
                                   "ca.anthropic.claude-opus-5-5", "auto"])
def test_run_sh_claude_rejects_other_models(tmp_path, model):
    result = _launcher(tmp_path)("--engine", "claude", "--model", model, "chat", "x")
    assert result.returncode == 2
    assert "not allowed for the claude engine" in result.stderr
    assert "claude:" not in result.stdout


@posix_only
@pytest.mark.parametrize("args", [["--engine"], ["--engine", "gemini", "chat", "x"], ["--engine="]])
def test_run_sh_rejects_a_bad_engine(tmp_path, args):
    result = _launcher(tmp_path)(*args)
    assert result.returncode == 2 and "--engine must be kiro or claude" in result.stderr


@posix_only
def test_run_sh_claude_only_runs_chat_and_resume(tmp_path):
    result = _launcher(tmp_path)("--engine", "claude", "login")
    assert result.returncode == 2 and "only chat and resume" in result.stderr


@posix_only
def test_run_sh_without_engine_is_the_kiro_engine(tmp_path):
    result = _launcher(tmp_path)("--engine", "kiro", "chat", "hi")
    assert result.returncode == 3  # the fake key fetch fails, exactly as today: kiro path was taken
    assert "Fetching KIRO_API_KEY" in result.stdout


@posix_only
def test_run_sh_claude_steering_has_always_on_files_only(tmp_path):
    run = _launcher(tmp_path, 'while [ $# -gt 0 ]; do [ "$1" = --append-system-prompt-file ] && f="$2"; shift; done; cat "$f"\n')
    result = run("--engine", "claude", "chat", "x")
    assert "ALWAYS-ON" in result.stdout
    assert "MANUAL-ONLY" not in result.stdout and "FILEMATCH-ONLY" not in result.stdout
    assert "inclusion:" not in result.stdout  # front matter is removed


@posix_only
def test_run_sh_claude_resume_uses_the_saved_session_id(tmp_path):
    run = _launcher(tmp_path)
    saved = tmp_path / "prev-session"
    saved.write_text("abc-123\n")
    assert "claude: --resume abc-123 -p --output-format" in run(
        "--engine", "claude", "resume", "go", "on", KR_CLAUDE_RESUME_FILE=str(saved)).stdout
    assert "claude: --continue -p --output-format" in run("--engine", "claude", "resume", "go", "on").stdout


@posix_only
def test_run_sh_claude_keeps_the_exit_code_and_pipes_through_the_filter(tmp_path):
    run = _launcher(tmp_path, 'echo "from claude"\necho "to stderr" >&2\nexit 7\n')
    result = run("--engine", "claude", "chat", "x")
    assert result.returncode == 7
    assert "from claude" in result.stdout and "to stderr" in result.stdout


@posix_only
def test_run_sh_claude_stops_on_sigterm_and_exits_143(tmp_path):
    marker = tmp_path / "claude.pid"
    # run.sh asks `claude --help` once for the optional flags: the fake answers that at once.
    run = _launcher(tmp_path, f'[ "$1" = --help ] && exit 0\necho $$ > "{marker}"\ntrap "exit 143" TERM\nwhile true; do sleep 0.1; done\n')
    proc = subprocess.Popen(["bash", str(run.script), "--engine", "claude", "chat", "x"], env=run.base_env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(100):
        if marker.exists() and marker.read_text().strip():
            break
        time.sleep(0.1)
    pid = int(marker.read_text())
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 143, (out, err)
    with pytest.raises(OSError):
        os.kill(pid, 0)  # claude is gone, not orphaned


# ── kr-remote ───────────────────────────────────────────────


def _spec(**extra):
    spec = {"mode": "run", "prompt": "x", "repo": {"slug": "a/b", "upstream": "https://github.com/a/b"}}
    spec.update(extra)
    return spec


@linux_only
def test_spec_without_engine_is_kiro(kr_remote):
    spec = _spec()
    kr_remote.validate_spec(spec)
    assert kr_remote.spec_engine(spec) == "kiro" and "engine" not in spec


@linux_only
@pytest.mark.parametrize("engine", ["gemini", "", 3, "Claude"])
def test_spec_rejects_an_unknown_engine(kr_remote, engine):
    with pytest.raises(kr_remote.JobError, match="engine must be"):
        kr_remote.validate_spec(_spec(engine=engine))


@linux_only
def test_spec_checks_claude_models(kr_remote):
    kr_remote.validate_spec(_spec(engine="claude", model="opus"))
    kr_remote.validate_spec(_spec(engine="claude", model=SONNET))
    kr_remote.validate_spec(_spec(engine="kiro", model="claude-sonnet-4.5"))  # Kiro model names are unchanged
    with pytest.raises(kr_remote.JobError, match="not allowed for the claude engine"):
        kr_remote.validate_spec(_spec(engine="claude", model="global.anthropic.claude-sonnet-5-5"))


def _old_job(kr_remote, job_id, engine):
    d = kr_remote.JOBS_DIR / job_id
    d.mkdir(parents=True)
    spec = {"mode": "run", "prompt": "x"}
    if engine:
        spec["engine"] = engine
    (d / "spec.json").write_text(json.dumps(spec))
    return d


@linux_only
def test_resume_refuses_an_engine_mismatch(kr_remote):
    _old_job(kr_remote, JOB_1, "claude")
    _old_job(kr_remote, JOB_2, None)
    resume = {"mode": "resume", "prompt": "go", "resume_job": JOB_1}
    with pytest.raises(kr_remote.JobError, match="same engine"):
        kr_remote.validate_spec(dict(resume, engine="kiro"))
    with pytest.raises(kr_remote.JobError, match="same engine"):
        kr_remote.validate_spec(dict(resume, resume_job=JOB_2, engine="claude"))
    kr_remote.validate_spec(dict(resume, engine="claude"))
    kr_remote.validate_spec(dict(resume, resume_job=JOB_2))


@linux_only
def test_resume_without_engine_takes_the_jobs_engine(kr_remote):
    _old_job(kr_remote, JOB_3, "claude")
    spec = {"mode": "resume", "prompt": "go", "resume_job": JOB_3}
    kr_remote.validate_spec(spec)
    assert spec["engine"] == "claude"


def _claude_home(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CLAUDE_DIR", str(tmp_path / "claude"))
    return tmp_path / "claude" / "projects"


@linux_only
def test_claude_state_is_saved_and_restored_under_the_new_workdir(kr_remote, tmp_path, monkeypatch):
    projects = _claude_home(kr_remote, tmp_path, monkeypatch)
    old_dir = projects / kr_remote.claude_project_name(Path("/work/" + JOB_4))
    (old_dir / "sess-1").mkdir(parents=True)
    (old_dir / "sess-1.jsonl").write_text('{"a":1}\n')
    (old_dir / "sess-1" / "sub.jsonl").write_text("{}\n")
    other = projects / "-other"
    other.mkdir()
    old_file = other / "old.jsonl"
    old_file.write_text("x")
    os.utime(old_file, (1, 1))  # another session's old conversation is left out
    job = kr_remote.JOBS_DIR / JOB_4
    job.mkdir(parents=True)
    (job / "claude-session-id").write_text("sess-1")
    assert kr_remote.save_claude_state(job, time.time() - 10, lambda m: None) == 2
    assert (job / "claude-state" / "state-complete").exists()
    assert not (job / "claude-state" / "-other").exists()
    shutil.rmtree(str(tmp_path / "claude"))
    messages = []
    new_workdir = Path("/work/" + JOB_5)
    assert kr_remote.restore_claude_state(JOB_4, new_workdir, messages.append) == 2
    new_dir = projects / kr_remote.claude_project_name(new_workdir)
    assert (new_dir / "sess-1.jsonl").read_text() == '{"a":1}\n'
    assert (new_dir / "sess-1" / "sub.jsonl").exists()
    assert any("restored 2 Claude conversation files" in m for m in messages)


@linux_only
def test_claude_restore_skips_an_incomplete_save(kr_remote, tmp_path, monkeypatch):
    _claude_home(kr_remote, tmp_path, monkeypatch)
    job = kr_remote.JOBS_DIR / JOB_6
    (job / "claude-state" / "-p").mkdir(parents=True)
    (job / "claude-state" / "-p" / "s.jsonl").write_text("{}")
    (job / "claude-state" / "state-incomplete").write_text("1")
    messages = []
    assert kr_remote.restore_claude_state(job.name, Path("/w"), messages.append) == 0
    assert any("incomplete" in m for m in messages)


@posix_only
@pytest.mark.parametrize("value", ["0", "0.0", "-1", "abc", "1e3", "5; ls"])
def test_run_sh_claude_rejects_a_budget_that_is_not_positive(tmp_path, value):
    run = _launcher(tmp_path)
    result = run("--engine", "claude", "chat", "go", KR_CLAUDE_MAX_USD=value)
    assert result.returncode == 2 and "KR_CLAUDE_MAX_USD" in result.stderr
    assert "claude:" not in result.stdout


@posix_only
@pytest.mark.parametrize("value,expected", [("", "20"), ("7.5", "7.5")])
def test_run_sh_claude_passes_the_budget(tmp_path, value, expected):
    run = _launcher(tmp_path)
    result = run("--engine", "claude", "chat", "go", KR_CLAUDE_MAX_USD=value)
    assert result.returncode == 0, result.stderr
    assert f"--max-budget-usd {expected} " in result.stdout


@posix_only
def test_run_sh_claude_uses_bedrock_region_and_prefix(tmp_path):
    run = _launcher(tmp_path, 'echo "claude: $*"\nenv | grep -E "^(ANTHROPIC_MODEL|AWS_REGION)="\n')
    result = run("--engine", "claude", "--model", "haiku", "chat", "go",
                 KR_BEDROCK_REGION="eu-west-1", KR_BEDROCK_PROFILE_PREFIX="eu")
    assert result.returncode == 0, result.stderr
    assert "--model eu.anthropic.claude-haiku-5-5" in result.stdout
    assert "AWS_REGION=eu-west-1" in result.stdout.splitlines()
    assert run("--engine", "claude", "chat", "go", KR_BEDROCK_PROFILE_PREFIX="x y").returncode == 2


@posix_only
def test_run_sh_claude_prompt_after_double_dash_and_repo_notes(tmp_path):
    run = _launcher(tmp_path, 'echo "claude: $*"\nf=""; while [ $# -gt 0 ]; do [ "$1" = --append-system-prompt-file ] && f="$2"; shift; done\ncat "$f"\n')
    work = Path(run.base_env["KIRO_WORKDIR"])
    (work / "CLAUDE.md").write_text("USE-TABS-HERE\n")
    result = run("--engine", "claude", "chat", "--help", "me")
    assert result.returncode == 0, result.stderr
    assert "-- --help me" in result.stdout
    assert "USE-TABS-HERE" in result.stdout and '<repository-notes file="CLAUDE.md">' in result.stdout


@posix_only
def test_run_sh_claude_cleans_up_when_terminated(tmp_path):
    tmpdir = tmp_path / "tmpdirs"
    tmpdir.mkdir()
    run = _launcher(tmp_path, 'echo $$ > "$KR_PIDFILE"\nexec sleep 30\n')
    env = dict(run.base_env, KR_PIDFILE=str(tmp_path / "pid"), TMPDIR=str(tmpdir))
    proc = subprocess.Popen(["bash", str(run.script), "--engine", "claude", "chat", "go"], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if (tmp_path / "pid").exists():
            break
        time.sleep(0.1)
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=20)
    assert not [p for p in tmpdir.iterdir() if p.is_dir()]  # the fifo directory is gone


@linux_only
def test_only_this_jobs_claude_conversations_are_saved(kr_remote, tmp_path, monkeypatch):
    projects = _claude_home(kr_remote, tmp_path, monkeypatch)
    mine, other = Path("/work/jobA"), Path("/work/jobB-other")
    for workdir, name in ((mine, "a"), (other, "b")):
        folder = projects / kr_remote.claude_project_name(workdir)
        folder.mkdir(parents=True)
        (folder / f"{name}.jsonl").write_text("{}\n")
    job = kr_remote.JOBS_DIR / JOB_4
    job.mkdir(parents=True)
    assert kr_remote.save_claude_state(job, time.time() - 10, lambda m: None, set(), mine) == 1
    assert (job / "claude-state" / kr_remote.claude_project_name(mine) / "a.jsonl").exists()
    assert not (job / "claude-state" / kr_remote.claude_project_name(other)).exists()
    # without a workdir only the wanted session ids are saved
    job2 = kr_remote.JOBS_DIR / JOB_5
    job2.mkdir(parents=True)
    assert kr_remote.save_claude_state(job2, time.time() - 10, lambda m: None, {"b"}) == 1
