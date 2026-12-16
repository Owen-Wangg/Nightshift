"""Tests for ns doctor with stubbed AWS clients (no real AWS calls)."""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from nightshift import doctor
from nightshift.config import Config, State

RUNTIME_ARN = "arn:aws:bedrock-agentcore:ca-central-1:123456789012:runtime/kr_runtime-abc123"
IMAGE_OLD = "123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-4"
IMAGE_NEW = "123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-5"
LOG_GROUP = "/aws/bedrock-agentcore/runtimes/kr_runtime-abc123-DEFAULT"


class Stub:
    """A client whose methods return or raise what the test configured."""

    def __init__(self, **methods):
        self.calls: dict[str, list] = {}
        self._methods = methods

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._methods:
            raise AttributeError(name)

        def call(**kwargs):
            self.calls.setdefault(name, []).append(kwargs)
            result = self._methods[name]
            if isinstance(result, BaseException):
                raise result
            return result

        return call


class FakeSession:
    def __init__(self, clients: dict[str, Stub]):
        self.clients = clients

    def client(self, name: str) -> Stub:
        if name not in self.clients:
            raise AssertionError(f"unexpected client {name}")
        return self.clients[name]


def runtime_reply(status="READY", image=IMAGE_OLD, memory=2048):
    reply = {"agentRuntimeName": "kr_runtime", "status": status,
             "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": image}}}
    if memory:
        reply["resourceConfigurations"] = [{"minimumMemoryInMiB": memory}]
    return reply


def stack_reply(status="UPDATE_COMPLETE", image=IMAGE_NEW):
    return {"Stacks": [{"StackStatus": status, "Parameters": [{"ParameterKey": "ImageUri", "ParameterValue": image}]}]}


def good_clients(**overrides) -> dict[str, Stub]:
    clients = {
        "sts": Stub(get_caller_identity={"Arn": "arn:aws:sts::1:assumed-role/dev/me"}),
        "bedrock-agentcore-control": Stub(get_agent_runtime=runtime_reply(image=IMAGE_NEW)),
        "ssm": Stub(get_parameter={"Parameter": {"Value": IMAGE_NEW}}),
        "s3": Stub(put_object={}, delete_object={}),
        "cloudformation": Stub(describe_stacks=stack_reply()),
        "logs": Stub(describe_log_groups={"logGroups": [{"logGroupName": LOG_GROUP, "retentionInDays": 30}]}),
    }
    clients.update(overrides)
    return clients


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A saved config, a fake AWS session and git on the PATH."""
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    cfg = Config(profile="dev", region="ca-central-1", prefix="kr", developer="alice", github_user="Alice",
                 bucket="kr-bucket", runtime_arn=RUNTIME_ARN, stack="kr-alice")
    cfg.save()
    holder = {"clients": good_clients()}
    monkeypatch.setattr(doctor, "make_session", lambda profile, region: FakeSession(holder["clients"]))
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/git")
    return holder


def run(quick=True):
    return doctor.run_doctor(quick)


def test_days_until_parses_both_formats_and_rejects_garbage():
    soon = (datetime.now(timezone.utc) + timedelta(days=10, hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")
    assert doctor._days_until(soon) == 10
    assert doctor._days_until("2000-01-01 00:00:00 GMT") < 0
    assert doctor._days_until("next tuesday") is None


def test_report_counts_only_failures_and_prints_the_fix(capsys):
    doctor._failures = 0
    doctor._report("ok", "fine")
    doctor._report("warn", "hmm", "do this")
    assert doctor._failures == 0
    doctor._report("FAIL", "broken", "fix it")
    assert doctor._failures == 1
    out = capsys.readouterr().out
    assert "[ok  ] fine\n" in out
    assert "[warn] hmm\n         fix: do this\n" in out
    assert "[FAIL] broken\n         fix: fix it\n" in out


def test_corrupt_settings_fail_with_onboard_hint(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("not json")
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Settings can't be used" in out
    assert "run `ns onboard`" in out


def test_quick_run_passes_when_everything_is_fine(env, capsys):
    assert run() == 0
    out = capsys.readouterr().out
    assert "[ok  ] Settings:" in out and "developer alice, ca-central-1" in out
    assert "[ok  ] AWS login: arn:aws:sts::1:assumed-role/dev/me" in out
    assert "[ok  ] git installed" in out
    assert "[ok  ] Runtime kr_runtime: READY, 2048 MiB" in out
    assert "[ok  ] Image: build-5 (latest)" in out
    assert "[ok  ] Upload access to s3://kr-bucket/exchange/alice/" in out
    assert "Quick checks passed." in out
    assert "problem(s)" not in out


def test_login_failure_stops_early_with_login_hint(env, capsys):
    import botocore.exceptions as be

    env["clients"]["sts"] = Stub(get_caller_identity=be.NoCredentialsError())
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] AWS login" in out
    assert "aws sso login --profile dev" in out
    assert "git installed" not in out


def test_login_failure_without_hint_prints_the_error(env, capsys):
    env["clients"]["sts"] = Stub(get_caller_identity=ValueError("boom"))
    assert run() == 1
    assert "fix: boom" in capsys.readouterr().out


def test_missing_git_fails(env, monkeypatch, capsys):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] git installed" in out
    assert "Install git" in out
    assert "1 problem(s) found." in out


@pytest.mark.parametrize("status", ["CREATING", "UPDATING"])
def test_runtime_changing_is_a_warning(env, status, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(status, IMAGE_NEW))
    assert run() == 0
    out = capsys.readouterr().out
    assert f"[warn] Runtime kr_runtime: {status}, 2048 MiB" in out
    assert "Still changing." in out


def test_runtime_in_bad_state_fails(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply("CREATE_FAILED"))
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Runtime kr_runtime: CREATE_FAILED" in out
    assert "Run `ns upgrade`" in out


def test_runtime_without_sizing_says_default(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(memory=0))
    run()
    assert "READY, default MiB" in capsys.readouterr().out


def test_runtime_lookup_error_fails_and_uses_the_runtime_id(env, capsys):
    control = Stub(get_agent_runtime=RuntimeError("not found"))
    env["clients"]["bedrock-agentcore-control"] = control
    assert run() == 1
    assert control.calls["get_agent_runtime"] == [{"agentRuntimeId": "kr_runtime-abc123"}]
    out = capsys.readouterr().out
    assert "[FAIL] Runtime" in out
    assert "not found. Run `ns onboard` again." in out
    assert "Image:" not in out  # nothing to compare against


def test_outdated_image_warns(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(image=IMAGE_OLD))
    assert run() == 0
    out = capsys.readouterr().out
    assert "[warn] Image: " in out and "; newer one available (" in out
    assert "fix: ns upgrade" in out


def test_image_parameter_error_is_a_warning(env, capsys):
    ssm = Stub(get_parameter=RuntimeError("denied"))
    env["clients"]["ssm"] = ssm
    assert run() == 0
    assert ssm.calls["get_parameter"] == [{"Name": "/kr/agent-image-uri"}]
    assert "[warn] Couldn't check for a newer image: denied" in capsys.readouterr().out


def test_upload_check_writes_then_deletes_under_the_developer_prefix(env):
    run()
    s3 = env["clients"]["s3"]
    put, = s3.calls["put_object"]
    assert put["Bucket"] == "kr-bucket" and put["Key"].startswith("exchange/alice/doctor-")
    assert s3.calls["delete_object"] == [{"Bucket": "kr-bucket", "Key": put["Key"]}]


def test_upload_failure_fails_with_permissions_hint(env, capsys):
    env["clients"]["s3"] = Stub(put_object=RuntimeError("AccessDenied"), delete_object={})
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Upload access for ns exec" in out
    assert "Ask an AWS admin for s3:PutObject and s3:DeleteObject" in out


def test_log_group_without_retention_warns(env, capsys):
    env["clients"]["logs"] = Stub(describe_log_groups={"logGroups": [{"logGroupName": LOG_GROUP}]})
    assert run() == 0
    out = capsys.readouterr().out
    assert "[warn] Runtime logs are kept forever (and billed)" in out
    assert "30-day retention" in out


def test_log_group_ignores_other_groups_with_the_same_prefix(env, capsys):
    other = {"logGroupName": LOG_GROUP + "-other"}
    env["clients"]["logs"] = Stub(describe_log_groups={"logGroups": [other]})
    run()
    assert "kept forever" not in capsys.readouterr().out


def test_log_group_error_is_informational(env, capsys):
    env["clients"]["logs"] = Stub(describe_log_groups=RuntimeError("nope"))
    assert run() == 0
    assert "[info] Couldn't look at the runtime log group: nope" in capsys.readouterr().out


# ------------------------------------------------------------------ full (non-quick) run


class FakeRemote:
    def __init__(self, report):
        self.report, self.commands = report, []

    def run_json(self, command):
        self.commands.append(command)
        if isinstance(self.report, BaseException):
            raise self.report
        return self.report


@pytest.fixture
def remote(env, monkeypatch):
    """Replace commands.Context so the runtime session returns a configurable report."""
    from nightshift import commands

    box = {"report": {}, "remote": None, "error": None}

    class FakeContext:
        def __init__(self, profile=None, region=None):
            if box["error"]:
                raise box["error"]

        @contextmanager
        def tool_session(self):
            box["remote"] = FakeRemote(box["report"])
            yield box["remote"]

    monkeypatch.setattr(commands, "Context", FakeContext)
    return box


def healthy_report(**extra):
    expires = (datetime.now(timezone.utc) + timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S UTC")
    report = {"cpus": 2, "memory_gb": 8, "node": "v24.0.0", "kiro_cli": "kiro 1.2", "storage_mounted": True,
              "kiro_key": True, "claude_version": "2.1.0 (Claude Code)", "claude_access": True,
              "claude_profile": "us.anthropic.claude-sonnet-5-5", "github_token": True, "github_login": "alice", "github_token_expires": expires}
    report.update(extra)
    return report


def test_full_run_passes_and_runs_kr_remote_doctor(env, remote, capsys):
    remote["report"] = healthy_report()
    assert run(quick=False) == 0
    captured = capsys.readouterr()
    assert remote["remote"].commands == ["/app/kr-remote doctor"]
    assert "Checking the runtime itself" in captured.err
    assert "[ok  ] Session: 2 vCPU, 8 GB, v24.0.0, kiro 1.2" in captured.out
    assert "[ok  ] Shared storage mounted at /mnt/s3files" in captured.out
    assert "[ok  ] Kiro engine: API key in Token Vault" in captured.out
    assert "[ok  ] GitHub token for alice, expires " in captured.out
    assert "All good." in captured.out


def test_runtime_session_error_fails_with_summary(env, remote, capsys):
    remote["error"] = ValueError("no session")
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Runtime session" in out and "fix: no session" in out
    assert "1 problem(s) found." in out


def test_runtime_session_error_uses_login_hint(env, remote, capsys):
    import botocore.exceptions as be

    remote["error"] = be.NoCredentialsError()
    run(quick=False)
    assert "aws sso login --profile dev" in capsys.readouterr().out


def test_missing_storage_and_kiro_key_fail(env, remote, capsys):
    remote["report"] = healthy_report(storage_mounted=False, kiro_key=False, kiro_key_error="No key.")
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Shared storage mounted at /mnt/s3files" in out
    assert "Run `ns upgrade`; if it still fails, check the developer stack's access point and runtime role." in out
    assert "[FAIL] Kiro API key (kiro-api-key in Token Vault) is missing" in out
    assert "Run `ns keys` and paste a new Kiro API key" in out
    assert "2 problem(s) found." in out


def test_missing_github_token_fails(env, remote, capsys):
    remote["report"] = healthy_report(github_token=False, github_token_error="Not stored.")
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] GitHub token (github-pat in Token Vault)" in out
    assert "fix: Run `ns keys` and paste a GitHub token." in out


def test_rejected_github_token_fails(env, remote, capsys):
    remote["report"] = healthy_report(github_token_error="Bad credentials")
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] GitHub token: Bad credentials" in out
    assert "then run `ns keys`." in out


def test_github_token_expiring_soon_warns(env, remote, capsys):
    soon = (datetime.now(timezone.utc) + timedelta(days=3, hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")
    remote["report"] = healthy_report(github_token_expires=soon)
    assert run(quick=False) == 0
    out = capsys.readouterr().out
    assert "[warn] GitHub token (alice) expires in 3 days" in out
    assert "fix: ns keys" in out


def test_github_token_unreadable_expiry_warns(env, remote, capsys):
    remote["report"] = healthy_report(github_token_expires="someday")
    assert run(quick=False) == 0
    out = capsys.readouterr().out
    assert "couldn't read its expiry date ('someday')" in out
    assert "Run `ns keys` to store a fresh token" in out


def test_github_token_without_expiry_is_ok(env, remote, capsys):
    remote["report"] = healthy_report(github_token_expires=None)
    run(quick=False)
    out = capsys.readouterr().out
    assert "[ok  ] GitHub token for alice\n" in out


def test_token_for_another_github_user_warns_case_insensitively(env, remote, capsys):
    remote["report"] = healthy_report(github_login="bob")
    assert run(quick=False) == 0
    assert "[warn] Token is for bob but ns is configured for Alice" in capsys.readouterr().out
    remote["report"] = healthy_report(github_login="ALICE")
    run(quick=False)
    assert "Token is for" not in capsys.readouterr().out


def test_recent_session_is_reported_as_possibly_running(env, remote, capsys):
    remote["report"] = healthy_report()
    state = State()
    state.touch_session("session-abcdef123456")
    state.save()
    assert run(quick=False) == 0
    out = capsys.readouterr().out
    assert "[info] Session ...123456 may still be running (billed while idle). End it: ns stop" in out


def test_stale_session_is_not_reported(env, remote, capsys):
    remote["report"] = healthy_report()
    state = State()
    state.touch_session("session-abcdef123456")
    state.session_used = time.time() - 10_000
    state.save()
    run(quick=False)
    assert "may still be running" not in capsys.readouterr().out


def test_failures_are_reset_between_runs(env, capsys):
    env["clients"]["s3"] = Stub(put_object=RuntimeError("x"), delete_object={})
    assert run() == 1
    env["clients"]["s3"] = Stub(put_object={}, delete_object={})
    assert run() == 0
    assert "Quick checks passed." in capsys.readouterr().out


def test_stack_in_progress_shows_both_images(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(image=IMAGE_OLD))
    env["clients"]["cloudformation"] = Stub(describe_stacks=stack_reply("UPDATE_IN_PROGRESS", IMAGE_NEW))
    assert run() == 0
    out = capsys.readouterr().out
    assert f"[warn] Stack kr-alice: UPDATE_IN_PROGRESS (runtime on {IMAGE_OLD}, stack parameter {IMAGE_NEW})" in out
    assert "--no-wait" in out


@pytest.mark.parametrize("status", ["UPDATE_ROLLBACK_FAILED", "ROLLBACK_COMPLETE"])
def test_failed_stack_fails(env, status, capsys):
    env["clients"]["cloudformation"] = Stub(describe_stacks=stack_reply(status))
    assert run() == 1
    assert f"[FAIL] Stack kr-alice: {status}" in capsys.readouterr().out


def test_first_deploy_failure_points_to_onboard_not_upgrade(env, capsys):
    env["clients"]["cloudformation"] = Stub(describe_stacks=stack_reply("ROLLBACK_COMPLETE"))
    assert run() == 1
    out = capsys.readouterr().out
    assert "ns onboard" in out and "`ns upgrade` can't fix this" in out


def test_rolled_back_update_warns(env, capsys):
    env["clients"]["cloudformation"] = Stub(describe_stacks=stack_reply("UPDATE_ROLLBACK_COMPLETE"))
    assert run() == 0
    assert "rolled back" in capsys.readouterr().out


def test_runtime_image_differing_from_a_finished_stack_warns(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(image=IMAGE_OLD))
    assert run() == 0
    assert "[warn] Stack kr-alice: UPDATE_COMPLETE" in capsys.readouterr().out


def test_unreadable_stack_is_a_warning(env, capsys):
    env["clients"]["cloudformation"] = Stub(describe_stacks=RuntimeError("denied"))
    assert run() == 0
    assert "[warn] Couldn't read stack kr-alice: denied" in capsys.readouterr().out


def test_a_higher_published_build_number_is_newer_even_when_the_string_sorts_lower(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(
        image="123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-9"))
    env["clients"]["ssm"] = Stub(get_parameter={"Parameter": {
        "Value": "123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-10"}})
    assert run() == 0
    out = capsys.readouterr().out
    assert "[warn] Image: " in out and "; newer one available (" in out and "fix: ns upgrade" in out


def test_a_runtime_on_a_higher_build_than_the_published_one_is_ahead_not_outdated(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(
        image="123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-19"))
    env["clients"]["ssm"] = Stub(get_parameter={"Parameter": {
        "Value": "123.dkr.ecr.ca-central-1.amazonaws.com/kr:build-18"}})
    assert run() == 0
    out = capsys.readouterr().out
    assert "[info] Image: " in out and "; ahead of the published image (" in out
    assert "newer one available" not in out and "[warn] Image" not in out


def test_a_runtime_pinned_to_a_git_tag_is_reported_as_pinned(env, capsys):
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(
        image="123.dkr.ecr.ca-central-1.amazonaws.com/kr:git-1a2b3c4d5e6f"))
    assert run() == 0
    out = capsys.readouterr().out
    assert "; pinned (published image: " in out and "newer one available" not in out


def test_same_build_number_in_another_repository_is_not_latest(env, capsys):
    other = "123.dkr.ecr.ca-central-1.amazonaws.com/someone-else:build-5"
    env["clients"]["bedrock-agentcore-control"] = Stub(get_agent_runtime=runtime_reply(image=other))
    env["clients"]["ecr"] = Stub(describe_images=RuntimeError("no"))
    assert run() == 0
    out = capsys.readouterr().out
    assert "pinned" in out
    assert "(latest)" not in out


def test_expired_github_token_fails(env, remote, capsys):
    gone = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S UTC")
    remote["report"] = healthy_report(github_token_expires=gone)
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] GitHub token (alice) expired" in out
    assert "ns keys" in out


def _claude(data, params=None, engines=("claude",)):
    lines = []
    doctor._report_claude({"claude_profile": "us.anthropic.claude-sonnet-5-5", **data}, engines,
                          lambda level, what, fix=None: lines.append((level, what, fix or "")), params)
    return lines


def test_a_failed_claude_version_shows_the_error_not_not_installed():
    (level, what, _fix), = _claude({"claude_version": None, "claude_version_error": "TimeoutExpired"})
    assert level == "FAIL" and "TimeoutExpired" in what and "not installed" not in what


@pytest.mark.parametrize("code, level, words", [
    ("ThrottlingException", "warn", "again in a minute"),
    ("ReadTimeoutError", "warn", "NAT gateway"),
    ("ValidationException", "FAIL", "BedrockProfilePrefix"),
    ("AccessDeniedException", "FAIL", "Bedrock > Model access")])
def test_bedrock_errors_get_the_right_advice(code, level, words):
    _, (got, _what, fix) = _claude({"claude_version": "2.1", "claude_access": False, "claude_access_error": code})
    assert got == level and words in fix


def test_throttling_does_not_tell_you_to_upgrade():
    _, (level, _, fix) = _claude({"claude_version": "2.1", "claude_access": False,
                                  "claude_access_error": "ThrottlingException"})
    assert level == "warn" and "upgrade" not in fix


def test_claude_check_uses_the_stack_region_and_profile_prefix():
    _, (_level, what, _) = _claude({"claude_version": "2.1", "claude_access": True},
                                  {"BedrockRegion": "eu-west-1", "BedrockProfilePrefix": "eu"})
    assert "eu.anthropic.claude-sonnet-5-5 in eu-west-1" in what


def test_a_missing_developer_stack_fails_and_doctor_exits_nonzero(env, capsys):
    env["clients"]["cloudformation"] = Stub(describe_stacks=Exception(
        "An error occurred (ValidationError) when calling the DescribeStacks operation: Stack with id kr-alice does not exist"))
    assert run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Stack kr-alice not found" in out and "ns onboard" in out


def test_a_zero_monthly_budget_is_an_info_row(env, capsys):
    reply = stack_reply()
    reply["Stacks"][0]["Parameters"].append({"ParameterKey": "MonthlyBudgetUsd", "ParameterValue": "0"})
    env["clients"]["cloudformation"] = Stub(describe_stacks=reply)
    run()
    assert "[info] No monthly budget alert is set" in capsys.readouterr().out
