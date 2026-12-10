"""kr engine selection: --engine, KR_ENGINE, the saved default, spec.json, kr status and the credits hint."""

from __future__ import annotations

import json
import time
from unittest.mock import MagicMock

import pytest
from test_commands import JOB, FakeRemote, FakeS3, add_job, fan_file, s3_job, use_remote, use_s3

from kiro_remote import cli, config
from kiro_remote import commands as c
from kiro_remote.config import JobRecord, KrError, State


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    config.Config(profile=None, region="ca-central-1", prefix="kr", developer="jane-doe", github_user="jane",
                  bucket="bkt", runtime_arn="arn:x:runtime/rt-1", stack="kr-dev-jane-doe").save()
    monkeypatch.setattr(c, "make_session", lambda *a: MagicMock())
    return c.Context()


def parse(*argv):
    return cli._parser().parse_args(list(argv))


# ------------------------------------------------------------------ argument parsing


@pytest.mark.parametrize("argv", [("run", "x"), ("fan", "f.txt"), ("resume", "x")])
def test_engine_flag_is_accepted_on_run_fan_and_resume(argv):
    assert parse(*argv, "--engine", "claude").engine == "claude"
    assert parse(*argv).engine is None


def test_engine_flag_rejects_other_values(capsys):
    with pytest.raises(SystemExit):
        parse("run", "x", "--engine", "gpt")


def test_engine_command_takes_an_optional_engine():
    assert parse("engine").engine is None
    assert parse("engine", "claude").engine == "claude"
    with pytest.raises(SystemExit):
        parse("engine", "gpt")


def test_completion_lists_the_engine_command_and_flag_values():
    words, values = cli._completion_tables(cli._parser())
    assert "engine" in words[""] and "--engine" in words["run"] and "--engine" in words["resume"]
    assert values["run --engine"] == ["kiro", "claude"]
    assert values["fan --engine"] == ["kiro", "claude"]


# ------------------------------------------------------------------ precedence


def test_default_is_kiro_without_flag_env_or_saved(ctx, monkeypatch):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    assert config.resolve_engine(None) == "kiro"
    assert config.default_engine()[1] == "built-in default"


def test_saved_engine_beats_the_default_and_env_beats_saved(ctx, monkeypatch):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    config.save_engine("claude")
    assert config.resolve_engine(None) == "claude"
    assert "config.json" in config.default_engine()[1]
    monkeypatch.setenv("KR_ENGINE", "kiro")
    assert config.resolve_engine(None) == "kiro"
    assert config.default_engine()[1] == "$KR_ENGINE"


def test_flag_beats_env_and_saved(ctx, monkeypatch):
    config.save_engine("claude")
    monkeypatch.setenv("KR_ENGINE", "claude")
    assert config.resolve_engine("kiro") == "kiro"


def test_a_bad_env_value_is_an_error(monkeypatch):
    monkeypatch.setenv("KR_ENGINE", "gpt")
    with pytest.raises(KrError, match="KR_ENGINE"):
        config.resolve_engine(None)


def test_save_engine_keeps_the_other_config_keys_and_still_loads(ctx):
    config.save_engine("claude")
    cfg = config.Config.load()
    assert cfg.bucket == "bkt" and cfg.engine == "claude"


def test_kr_engine_prints_and_saves(ctx, monkeypatch, capsys):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    assert cli._dispatch(parse("engine")) == 0
    assert capsys.readouterr().out.startswith("kiro (built-in default)")
    assert cli._dispatch(parse("engine", "claude")) == 0
    assert "claude" in capsys.readouterr().out
    cli._dispatch(parse("engine"))
    assert capsys.readouterr().out.startswith("claude (saved in ")


def test_kr_engine_save_needs_an_onboarded_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    with pytest.raises(KrError, match="kr onboard"):
        config.save_engine("claude")


# ------------------------------------------------------------------ models


def test_claude_models_accept_aliases_and_full_ids():
    assert config.claude_model("sonnet") == "us.anthropic.claude-sonnet-5-5"
    assert config.claude_model("Haiku") == "us.anthropic.claude-haiku-5-5"
    assert config.claude_model("us.anthropic.claude-opus-5-5") == "us.anthropic.claude-opus-5-5"
    assert config.claude_model(None) is None


@pytest.mark.parametrize("bad", ["claude-sonnet-4-5", "global.anthropic.claude-sonnet-5-5", "opus-5"])
def test_claude_models_reject_everything_else(bad):
    with pytest.raises(KrError, match="sonnet, haiku or opus"):
        config.claude_model(bad)


def test_kiro_keeps_any_model(ctx, monkeypatch):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    assert c.engine_and_model("kiro", "claude-sonnet-4-5") == ("kiro", "claude-sonnet-4-5")


# ------------------------------------------------------------------ spec.json and the job record


def test_kiro_run_has_no_engine_key(ctx, monkeypatch):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False) == 0
    assert "engine" not in json.loads(remote.stdin[0])
    assert State.load().jobs[-1].engine == "kiro"


def test_claude_run_writes_engine_and_the_full_model_id(ctx, monkeypatch):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_run(ctx, "Fix it", "o/r", None, "haiku", True, False, engine="claude") == 0
    spec = json.loads(remote.stdin[0])
    assert spec["engine"] == "claude" and spec["model"] == "us.anthropic.claude-haiku-5-5"
    assert State.load().jobs[-1].engine == "claude"


def test_claude_run_rejects_a_bad_model_before_starting(ctx, monkeypatch):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match="sonnet, haiku or opus"):
        c.cmd_run(ctx, "Fix it", "o/r", None, "gpt-4", True, False, engine="claude")
    assert remote.commands == []


def test_the_saved_default_is_used_by_run(ctx, monkeypatch):
    monkeypatch.delenv("KR_ENGINE", raising=False)
    config.save_engine("claude")
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    c.cmd_run(ctx, "Fix it", "o/r", None, None, True, False)
    assert json.loads(remote.stdin[0])["engine"] == "claude"


def test_fan_puts_the_engine_in_every_spec(ctx, monkeypatch, tmp_path):
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    assert c.cmd_fan(ctx, fan_file(tmp_path, "A\nB\n"), "o/r", None, "opus", False, engine="claude") == 0
    specs = [item["spec"] for item in remote.start_many_calls[0]]
    assert all(s["engine"] == "claude" and s["model"] == "us.anthropic.claude-opus-5-5" for s in specs)
    assert {j.engine for j in State.load().jobs} == {"claude"}


def test_resume_follows_the_engine_of_the_job(ctx, monkeypatch):
    ctx.state.add_job(JobRecord(id=JOB, session="sess-0123456789", mode="run", repo="o/r", summary="s",
                                started=time.time(), engine="claude"))
    monkeypatch.setenv("KR_ENGINE", "kiro")
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "more", "sonnet", True) == 0
    spec = json.loads(remote.stdin[0])
    assert spec["engine"] == "claude" and spec["model"] == "us.anthropic.claude-sonnet-5-5"
    assert State.load().jobs[-1].engine == "claude"


def test_resume_refuses_a_different_engine(ctx, monkeypatch):
    add_job(ctx)
    remote = use_remote(ctx, monkeypatch, FakeRemote())
    with pytest.raises(KrError, match="same engine"):
        c.cmd_resume(ctx, "abcd", "more", None, True, engine="claude")
    assert remote.commands == []


def test_resume_of_a_kiro_job_ignores_the_claude_default(ctx, monkeypatch):
    add_job(ctx)
    monkeypatch.setenv("KR_ENGINE", "claude")
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, "/work/j1\n")]))
    assert c.cmd_resume(ctx, "abcd", "more", "any-model", True) == 0
    spec = json.loads(remote.stdin[0])
    assert "engine" not in spec and spec["model"] == "any-model"


def test_old_state_records_without_an_engine_still_load(ctx):
    path = config.config_dir() / "state.json"
    path.write_text(json.dumps({"jobs": [{"id": "j1", "session": "s", "mode": "run", "repo": None,
                                          "summary": "x", "started": 1.0}]}))
    assert [j.engine for j in State.load().jobs] == ["kiro"]


# ------------------------------------------------------------------ kr status


def test_status_shows_the_engine_in_the_mode_column(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-live-123456")
    ctx.state.add_job(JobRecord(id=JOB, session="s", mode="run", repo="o/r", summary="s",
                                started=time.time(), engine="claude"))
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    jobs = [{"id": JOB, "state": "finished:0", "mode": "run", "started_at": started, "repo": "o/r", "summary": "x"},
            {"id": "j20260101-000001-ffff", "state": "running", "mode": "exec", "started_at": started,
             "repo": "o/r", "summary": "y"}]
    use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[jobs]))
    assert c.cmd_status(ctx) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "MODE       " in lines[0] and "run/claude " in lines[1]
    assert lines[0].index("AGE") == lines[1].index("10m")
    assert " exec " in lines[2] and "claude" not in lines[2]


def test_status_without_claude_jobs_keeps_the_old_widths(ctx, monkeypatch, capsys):
    ctx.state.touch_session("sess-live-123456")
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    jobs = [{"id": JOB, "state": "finished:0", "mode": "run", "started_at": started, "repo": "o/r", "summary": "x"}]
    use_remote(ctx, monkeypatch, FakeRemote("sess-live-123456", json_replies=[jobs]))
    c.cmd_status(ctx)
    assert capsys.readouterr().out.splitlines()[0].startswith(f"{'JOB':<6} {'STATE':<12} {'MODE':<7} {'AGE':>4}  ")


def test_status_reads_the_engine_from_spec_json_in_s3(ctx, monkeypatch, capsys):
    objects = s3_job(JOB, code=0)
    key = next(k for k in objects if k.endswith("spec.json"))
    objects[key] = json.dumps({"mode": "run", "repo": {"slug": "o/r"}, "prompt": "p", "engine": "claude"})
    use_s3(ctx, monkeypatch, FakeS3(objects))
    assert c.cmd_status(ctx) == 0
    assert "run/claude" in capsys.readouterr().out


# ------------------------------------------------------------------ credits hint


def run_with_log(ctx, monkeypatch, state, log, engine=None):
    remote = use_remote(ctx, monkeypatch, FakeRemote(run_replies=[(0, log)]))
    monkeypatch.setattr(c, "follow", lambda remote, job_id: state)
    return c.cmd_run(ctx, "Fix it", "o/r", None, None, False, False, engine=engine), remote


@pytest.mark.parametrize("log", ["Error: You have run out of credits", "monthly Quota exceeded",
                                 "Usage limit reached for this plan"])
def test_failed_kiro_job_with_credit_error_prints_the_hint(ctx, monkeypatch, capsys, log):
    rc, _ = run_with_log(ctx, monkeypatch, "1", log, "kiro")
    assert rc == 1
    assert c.CREDITS_HINT in capsys.readouterr().err
    assert c.CREDITS_HINT == "Out of Kiro credits? Switch with: kr engine claude"


def test_no_hint_for_other_failures_success_or_claude(ctx, monkeypatch, capsys):
    run_with_log(ctx, monkeypatch, "1", "tests failed", "kiro")
    run_with_log(ctx, monkeypatch, "0", "credits", "kiro")
    run_with_log(ctx, monkeypatch, "1", "credits", "claude")
    assert c.CREDITS_HINT not in capsys.readouterr().err
