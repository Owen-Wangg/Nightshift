"""Throttle retries in kiro/kr-remote: which ends are retried, the waits, KR_THROTTLE_RETRIES, the log offset."""

from __future__ import annotations

import sys

import pytest
import test_commands
import test_runtime

kr_remote = test_runtime.kr_remote  # the fixture that loads kiro/kr-remote

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc; kr-remote runs on Linux")

THROTTLE = {"reason": "kiro-throttle", "engine": "kiro", "message": "x"}
BEDROCK = {"reason": "bedrock-throttle", "engine": "claude", "message": "x"}
NO_JITTER = lambda top: 0
FULL_JITTER = lambda top: top


def simulate(mod, outcomes, retries=2, timeout=8 * 3600, jitter=NO_JITTER):
    """Run the retry decision as cmd_run does, with a fake clock and sleep. `outcomes` are the verdicts of the
    successive attempts (a dict, or None for an end that is not an engine problem; each attempt takes 10 s)."""
    now = [0.0]
    slept, logs = [], []
    done = 0
    for verdict in outcomes:
        now[0] += 10
        delay = mod.throttle_retry_delay(verdict, done, retries, timeout - now[0], jitter)
        if delay is None:
            break
        done += 1
        logs.append(f"engine throttled, retry {done} of {retries} in {delay} s")
        slept.append(delay)
        now[0] += delay  # the fake sleep
    return done, slept, logs


@linux_only
@pytest.mark.parametrize("verdict", [THROTTLE, BEDROCK])
def test_throttle_is_retried_three_times_with_exponential_backoff(kr_remote, verdict):
    done, slept, logs = simulate(kr_remote, [verdict] * 4, retries=3, jitter=FULL_JITTER)
    assert (done, slept) == (3, [20, 40, 80])
    assert logs[1] == "engine throttled, retry 2 of 3 in 40 s"


@linux_only
def test_backoff_is_capped_and_full_jitter_can_be_short(kr_remote):
    assert simulate(kr_remote, [THROTTLE] * 6, retries=5, jitter=FULL_JITTER)[1] == [20, 40, 80, 160, 180]
    assert simulate(kr_remote, [THROTTLE] * 2, retries=3, jitter=NO_JITTER)[1] == [5, 5]  # never under the minimum


@linux_only
def test_default_jitter_stays_within_bounds(kr_remote):
    for _ in range(50):
        assert 5 <= kr_remote.throttle_retry_delay(THROTTLE, 0, 3, 10_000) <= 20
        assert 5 <= kr_remote.throttle_retry_delay(THROTTLE, 5, 9, 10_000) <= 180


@linux_only
def test_a_successful_retry_stops_the_loop(kr_remote):
    assert simulate(kr_remote, [THROTTLE, None])[0] == 1


@linux_only
@pytest.mark.parametrize("reason", ["kiro-credits", "kiro-auth", "bedrock-quota", "bedrock-denied"])
def test_other_engine_reasons_are_never_retried(kr_remote, reason):
    assert kr_remote.throttle_retry_delay({"reason": reason, "engine": "kiro", "message": "x"}, 0, 2, 10_000) is None


@linux_only
def test_a_normal_failure_is_never_retried(kr_remote):
    assert kr_remote.throttle_retry_delay(None, 0, 2, 10_000) is None


@linux_only
def test_a_cancel_is_never_classified_so_never_retried(kr_remote):
    # kr cancel ends the job with 128 + signal; the classifier returns None for it, even with throttle text.
    verdict = kr_remote.classify_engine_unavailable("kiro", 143, "ClientThrottleError\n")
    assert verdict is None and kr_remote.throttle_retry_delay(verdict, 0, 2, 10_000) is None


@linux_only
def test_zero_retries_disables(kr_remote):
    assert simulate(kr_remote, [THROTTLE], retries=0)[0] == 0


@linux_only
def test_the_wait_is_capped_by_the_time_left(kr_remote):
    assert kr_remote.throttle_retry_delay(THROTTLE, 1, 2, 100, FULL_JITTER) == 40  # 100 s left, 60 s kept
    assert kr_remote.throttle_retry_delay(THROTTLE, 0, 2, 59) is None  # no room for another attempt
    done, slept, _ = simulate(kr_remote, [THROTTLE] * 3, timeout=120, jitter=FULL_JITTER)
    assert done == 2 and slept == [20, 20]  # 20 s, then 40 s cut to 20 s: 80 s left minus the 60 s kept for the attempt


@linux_only
@pytest.mark.parametrize("value,expected", [(None, 3), ("", 3), ("x", 3), ("0", 0), ("1", 1), ("5", 5), ("-3", 0), ("99", 10)])
def test_env_sets_the_retry_count(kr_remote, monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("KR_THROTTLE_RETRIES", raising=False)
    else:
        monkeypatch.setenv("KR_THROTTLE_RETRIES", value)
    assert kr_remote.throttle_retries() == expected


@linux_only
def test_a_retry_is_judged_by_its_own_log_only(kr_remote, tmp_path, monkeypatch):
    monkeypatch.setattr(kr_remote, "JOBS_DIR", tmp_path)
    job = test_commands.JOB
    (tmp_path / job).mkdir()
    first = "ClientThrottleError\n[kr] engine throttled, retry 1 of 2 in 30 s\n"
    log = tmp_path / job / "output.log"
    log.write_text(first + "some other failure\n")
    assert kr_remote.job_engine_unavailable(job, "kiro", 1)["reason"] == "kiro-throttle"
    assert kr_remote.job_engine_unavailable(job, "kiro", 1, len(first.encode())) is None
    assert kr_remote.job_engine_unavailable(job, "kiro", 1, len(first.encode()) + 100) is None


def _drive(mod, tmp_path, monkeypatch, spec, outputs, stack=None):
    """Run cmd_run for a claude `run` job. `outputs` are the log lines each attempt writes; returns the
    (command, env) of every attempt."""
    import json
    import types

    if stack is None:
        monkeypatch.delenv("KR_CLAUDE_MAX_USD", raising=False)
    else:
        monkeypatch.setenv("KR_CLAUDE_MAX_USD", stack)
    job = tmp_path / "jobs" / "job-b"
    job.mkdir()
    base = {"mode": "run", "engine": "claude", "_context": "ORIGINAL TASK", "repo": {"slug": "a/b"}}
    (job / "spec.json").write_text(json.dumps({**base, **spec}))
    calls = []

    def runner(cmd, timeout, **kw):
        calls.append((list(cmd), dict(kw["env"])))
        kw["stdout"].write(outputs[len(calls) - 1].encode())
        return types.SimpleNamespace(returncode=1 if len(calls) <= len(outputs) - 1 else 0).returncode

    monkeypatch.setattr(mod, "run_job_process", runner)
    monkeypatch.setattr(mod, "prepare", lambda *a: (tmp_path, None))
    monkeypatch.setattr(mod, "git_read", lambda *a, **k: types.SimpleNamespace(stdout="abc", returncode=0))
    monkeypatch.setattr(mod, "unpushed_work", lambda *a, **k: [])
    monkeypatch.setattr(mod, "save_results", lambda *a, **k: None)
    monkeypatch.setattr(mod, "throttle_retry_delay", lambda *a, **k: 0 if a[1] < 1 else None)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(mod.signal, "signal", lambda *a: None)
    mod.MARKER_DIR.mkdir()
    mod.cmd_run("job-b")
    return calls


THROTTLED_LOG = "[claude] result: error (error), usd 3.5\nThrottlingException\n"


@linux_only
@pytest.mark.parametrize("spec_value,stack,expected", [(2, "20", "2"), (100, "20", "20"), (0.5, None, "0.5"),
                                                        (None, "20", "20")])
def test_job_max_usd_reaches_run_sh(kr_remote, tmp_path, monkeypatch, spec_value, stack, expected):
    spec = {} if spec_value is None else {"max_usd": spec_value}
    calls = _drive(kr_remote, tmp_path, monkeypatch, spec, ["fine\n"], stack)
    assert calls[0][1]["KR_CLAUDE_MAX_USD"] == expected


@linux_only
@pytest.mark.parametrize("bad", [0, -1, "5", True, float("inf"), float("nan")])
def test_a_bad_max_usd_fails_the_job(kr_remote, bad):
    with pytest.raises(kr_remote.JobError):
        kr_remote.effective_max_usd({"max_usd": bad}, "20")


@linux_only
def test_throttle_retry_without_a_conversation_reruns_the_task_with_the_rest_of_the_budget(
        kr_remote, tmp_path, monkeypatch):
    calls = _drive(kr_remote, tmp_path, monkeypatch, {"max_usd": 10}, [THROTTLED_LOG, "ok\n"], "20")
    assert len(calls) == 2
    assert calls[1][0][-2:] == ["chat", "ORIGINAL TASK"]
    assert calls[1][1]["KR_CLAUDE_MAX_USD"] == "6.5"
    assert calls[0][1]["KR_CLAUDE_MAX_USD"] == "10"


@linux_only
def test_throttle_retry_with_a_conversation_resumes(kr_remote, tmp_path, monkeypatch):
    original = kr_remote.read_text
    monkeypatch.setattr(kr_remote, "read_text",
                        lambda p, *a: "abc-123" if str(p).endswith(kr_remote.CLAUDE_SESSION_FILE) else original(p, *a))
    calls = _drive(kr_remote, tmp_path, monkeypatch, {}, [THROTTLED_LOG, "ok\n"], "20")
    assert calls[1][0][-2:] == ["resume", kr_remote.THROTTLE_NOTE]
    assert calls[1][1]["KR_CLAUDE_MAX_USD"] == "16.5"


@linux_only
def test_no_retry_when_the_budget_is_used_up(kr_remote, tmp_path, monkeypatch):
    calls = _drive(kr_remote, tmp_path, monkeypatch, {"max_usd": 3}, ["[claude] result: error, usd 3.5\n", "ok\n"])
    assert len(calls) == 1


def test_throttle_retries_is_a_runtime_env_key(kr_remote):
    assert "KR_THROTTLE_RETRIES" in kr_remote.RUNTIME_ENV_KEYS
