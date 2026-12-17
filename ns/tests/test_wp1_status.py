"""WP1: cost, time and failure reason in `ns status`, stale filters, prompt decoding, job_age, migrate."""

import codecs
import json
import time

import pytest
from test_commands import FakeS3

from nightshift import commands as c
from nightshift import extras, wait
from nightshift.config import NsError

PREFIX = "jobs/dev/"


def result_json(**over):
    data = {"exit_code": 0, "status": "clean", "began_at": 1000, "ended_at": 1252,
            "usage": {"cost_usd": 0.42, "cost_source": "reported", "turns": 3, "duration_ms": 9000},
            "counts": {"blocked": 0, "guard": []}}
    data.update(over)
    return json.dumps(data)


def test_read_job_result_prefers_result_live_and_keeps_the_few_fields():
    s3 = FakeS3({PREFIX + "result-live": result_json(), PREFIX + "result.json": result_json(usage={})})
    got = c.read_job_result(s3, "b", PREFIX)
    assert got["cost_usd"] == 0.42 and got["cost_source"] == "reported" and got["duration_s"] == 252
    assert c.read_job_result(FakeS3({PREFIX + "result.json": result_json()}), "b", PREFIX)["cost_usd"] == 0.42
    assert c.read_job_result(FakeS3({PREFIX + "result.json": "not json"}), "b", PREFIX) is None
    assert c.read_job_result(FakeS3(), "b", PREFIX) is None


def test_cost_is_dash_when_unknown_and_never_zero():
    unknown = c.read_job_result(FakeS3({PREFIX + "result.json": result_json(
        usage={"cost_usd": None, "cost_source": "unknown"})}), "b", PREFIX)
    assert c.cost_text(unknown) == "-" and c.cost_text(None) == "-"
    assert c.cost_text({"cost_usd": 0.4234, "cost_source": "reported"}) == "~$0.42"


@pytest.mark.parametrize("seconds,text", [(None, "-"), (9, "9s"), (252, "4m12s"), (3720, "1h02m")])
def test_duration_text(seconds, text):
    assert c.duration_text(seconds) == text


def job(state, result=None, **extra):
    return {"id": "j20260101-000000-abcdef", "state": state, "mode": "run", "result": result or {}, **extra}


@pytest.mark.parametrize("row,code,text", [
    (job("finished:1", {"engine_retries": 3}, engine_unavailable={"reason": "bedrock-throttle"}),
     "engine_unavailable", "throttled by Bedrock after 3 retries"),
    (job("finished:1", {"reason": "budget-exceeded", "max_usd": 20}), "budget", "hit the $20 spend cap (--max-usd)"),
    (job("finished:124"), "timeout", "timed out (job time limit)"),
    (job("finished:125"), "session_ended", "session ended before the job finished"),
    (job("stopped"), "session_ended", "session ended before the job finished"),
    (job("finished:5", {"branch": "agent/x"}), "unpushed", "commits not pushed; saved to agent/x"),
    (job("finished:6"), "setup_guard", "setup guard stopped the job"),
    (job("finished:143"), "cancelled", "cancelled"),
    (job("finished:1", {"blocked": 2, "guard_msg": "git push --force"}), "guard_blocked",
     "guard blocked 2 command(s): git push --force"),
    (job("finished:1", {"status": "failed", "reason": "push denied"}), "work_not_saved", "work not saved: push denied"),
    (dict(job("finished:2"), mode="exec"), "command_failed", "command exited 2"),
    (job("finished:1"), "exit", "exit 1"),
])
def test_failure_reason_order(row, code, text):
    assert c.failure_info(row) == (code, text)
    assert c.failure_reason(row) == text


def test_failure_reason_none_for_success_and_running():
    assert c.failure_reason(job("finished:0")) is None
    assert c.failure_reason(job("running")) is None
    assert c.failure_reason(job("stale")) is None


def test_engine_unavailable_wins_over_the_spend_cap():
    row = job("finished:1", {"reason": "budget-exceeded"}, engine_unavailable={"reason": "kiro-credits"})
    assert c.failure_info(row)[0] == "engine_unavailable"


def test_status_json_always_has_engine_and_the_new_keys():
    row = job("finished:124", {"duration_s": 60.0, "cost_usd": 0.1, "cost_source": "reported"}, engine="claude")
    out = c._status_json(row, time.time())
    assert out["engine"] == "claude" and out["exit_code"] == 124 and out["duration_s"] == 60.0
    assert out["cost_usd"] == 0.1 and out["cost_source"] == "reported" and out["failure_code"] == "timeout"
    kiro = c._status_json(job("finished:0", engine=None, started_at=""), time.time())
    assert kiro["engine"] is None and kiro["cost_usd"] is None and kiro["cost_source"] == "unknown"
    assert kiro["failure_reason"] is None


def test_clean_rows_strips_control_characters_from_summary_repo_and_id():
    rows = c._clean_rows([{"id": "j1\x1b[31m", "state": "running", "summary": "do\x1b[2Jit\x07 now", "repo": "o/\x1br"}])
    assert rows[0]["summary"] == "doit now" and rows[0]["repo"] == "o/r" and rows[0]["id"] == "j1"


def test_day_total_counts_priced_and_unpriced_jobs_started_today():
    now = time.gmtime()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", now)
    jobs = [{"started_at": stamp, "result": {"cost_usd": 0.3, "cost_source": "reported"}},
            {"started_at": stamp, "result": {"cost_usd": 0.14, "cost_source": "reported"}},
            {"started_at": stamp, "state": "running"}, {"started_at": "2001-01-01T00:00:00Z"}]
    line = c._day_total(jobs)
    assert line.startswith("Today: $0.44 across 2 jobs; 1 not priced")
    assert c._day_total([{"started_at": "2001-01-01T00:00:00Z"}]) is None


def test_job_from_s3_reads_the_result_of_a_finished_job():
    s3 = FakeS3({PREFIX + "spec.json": json.dumps({"mode": "run", "engine": "claude", "prompt": "p", "max_usd": 20}),
                 PREFIX + "exit_code": "1", PREFIX + "result.json": result_json(exit_code=1, reason="budget-exceeded")})
    row = c._job_from_s3(s3, "b", PREFIX, time.time())
    assert row["state"] == "finished:1" and row["result"]["cost_usd"] == 0.42
    assert c.failure_reason(row) == "hit the $20 spend cap (--max-usd)"


def test_job_age_parses_the_real_job_id_format():
    now = time.mktime(time.gmtime(0)) * 0 + 1_800_000_000
    started = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - 100))
    assert wait.job_age(f"j{started}-71f49b", now) == pytest.approx(100, abs=1)
    assert wait.job_age("nonsense", now) is None


def fan(tmp_path, data: bytes):
    path = tmp_path / "fan.txt"
    path.write_bytes(data)
    return str(path)


def test_fan_file_ignores_trailing_blank_lines_but_not_inner_ones(tmp_path):
    assert c.read_fan_prompts(fan(tmp_path, b"one\ntwo\n\n  \n"), 8) == ["one", "two"]
    with pytest.raises(NsError, match="line 2: the prompt is empty"):
        c.read_fan_lines(fan(tmp_path, b"one\n\ntwo\n"), 8)
    with pytest.raises(NsError, match="no prompts"):
        c.read_fan_lines(fan(tmp_path, b"\n\n"), 8)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig"])
def test_prompt_file_accepts_utf16_with_bom_and_utf8_bom(tmp_path, encoding):
    assert c.read_fan_prompts(fan(tmp_path, "héllo\nwörld\n".encode(encoding)), 8) == ["héllo", "wörld"]


def test_prompt_file_in_another_encoding_says_save_as_utf8(tmp_path):
    with pytest.raises(NsError, match="Save it as UTF-8"):
        c.read_fan_prompts(fan(tmp_path, "héllo\n".encode("latin-1")), 8)
    assert c.decode_prompt_bytes(codecs.BOM_UTF16_BE + "ab".encode("utf-16-be"), "x") == "ab"


def test_stdin_prompts_accept_utf16(monkeypatch):
    import io
    import sys
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("a\nb\n".encode("utf-16"))))
    assert c.read_fan_prompts("-", 8) == ["a", "b"]


def test_running_filter_includes_stale_and_failed_filter_notes_the_hidden_ones(monkeypatch, capsys):
    assert extras.job_matches({"state": "stale"}, True, False)
    assert not extras.job_matches({"state": "stale"}, False, True)
    rows = [{"state": "stale"}, {"state": "finished:1"}, {"state": "running"}]

    def fake_status(ctx, select=None, as_json=False, none_note=None):
        assert [r for r in rows if select(r)] == [rows[1]]
        return 0

    monkeypatch.setattr(c, "cmd_status", fake_status)
    assert extras.cmd_status(None, failed=True) == 0
    assert "1 stale job(s) not shown" in capsys.readouterr().err


def test_handoff_hint_goes_through_the_progress_stream(monkeypatch, capsys):
    monkeypatch.setenv("NS_PROGRESS", "stdout")
    c.print_handoff_hint("j20260101-000000-abcdef", {"reason": "kiro-credits", "engine": "kiro", "message": "m"})
    out = capsys.readouterr()
    assert "Continue on claude" in out.out and out.err == ""


def test_migrate_does_not_crash_on_a_read_only_old_folder_and_warns_about_ns_config_dir(tmp_path, monkeypatch, capsys):
    import os
    old, new = tmp_path / ".kiro-remote", tmp_path / ".nightshift"
    old.mkdir()
    (old / "config.json").write_text("{}")
    monkeypatch.setattr("nightshift.config.legacy_config_dir", lambda: old)
    monkeypatch.setattr("nightshift.config.new_config_dir", lambda: new)
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path / "elsewhere"))

    def deny(path, text):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr("nightshift.config.atomic_write", deny)
    assert extras.cmd_migrate(True) == 0
    err = capsys.readouterr().err
    assert (new / "config.json").exists() and "read-only" in err and "NS_CONFIG_DIR is set" in err
    assert os.environ["NS_CONFIG_DIR"]
