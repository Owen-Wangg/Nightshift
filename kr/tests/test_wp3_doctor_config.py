"""WP3: ns doctor before and after onboarding, config_dir with a stray folder, engine order, stale lock."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from nightshift import config, doctor
from nightshift.config import ENGINES, KrError, file_lock


class Client:
    exceptions = None

    def __init__(self, **methods):
        self._methods = methods

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._methods:
            raise AttributeError(name)

        def call(**kwargs):
            value = self._methods[name]
            if isinstance(value, BaseException):
                raise value
            return value

        return call


class Session:
    region_name = "ca-central-1"

    def __init__(self, clients):
        self.clients = clients

    def client(self, name, **kwargs):
        return self.clients[name]


# --- config -------------------------------------------------------------------------------------------------


def test_engines_put_claude_first():
    assert ENGINES == ("claude", "kiro")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("KR_CONFIG_DIR", raising=False)
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def test_empty_new_dir_does_not_hide_legacy_config(home):
    (home / ".nightshift").mkdir()
    (home / ".kiro-remote").mkdir()
    (home / ".kiro-remote" / "config.json").write_text("{}")
    assert config.config_dir() == home / ".kiro-remote"


def test_new_dir_with_config_wins(home):
    for name in (".nightshift", ".kiro-remote"):
        (home / name).mkdir()
        (home / name / "config.json").write_text("{}")
    assert config.config_dir() == home / ".nightshift"


def test_legacy_without_config_and_absent_new_still_legacy_and_none_is_new(home):
    assert config.config_dir() == home / ".nightshift"
    (home / ".kiro-remote").mkdir()
    assert config.config_dir() == home / ".kiro-remote"


def test_stale_lock_is_taken_over_within_the_timeout(tmp_path):
    lock = tmp_path / "state.lock"
    lock.write_text("dead")
    old = time.time() - 20
    os.utime(lock, (old, old))
    started = time.monotonic()
    with file_lock(lock):
        pass
    assert time.monotonic() - started < 5


def test_hints_say_ns(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    with pytest.raises(KrError) as error:
        config.Config.load()
    assert "`ns onboard`" in str(error.value) and "kr" not in str(error.value).replace("KR", "")


# --- doctor before onboarding -------------------------------------------------------------------------------


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path / "none"))
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/usr/bin/{name}")


def stacks(found: bool):
    missing = ClientError({"Error": {"Code": "ValidationError", "Message": "Stack with id kr-base does not exist"}},
                          "DescribeStacks")
    cf = Client(describe_stacks={"Stacks": [{"StackStatus": "CREATE_COMPLETE", "Outputs": []}]} if found
                else missing)
    cf.exceptions = SimpleNamespace(ClientError=ClientError)
    return {"sts": Client(get_caller_identity={"Arn": "arn:aws:sts::1:assumed-role/dev/me"}), "cloudformation": cf}


def test_before_onboarding_ends_with_next_onboard(fresh, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "make_session", lambda p, r: Session(stacks(True)))
    assert doctor.run_doctor(True) == 0
    out = capsys.readouterr().out
    assert "git installed" in out and "AWS login" in out and "AWS Region: ca-central-1" in out
    assert "Shared base stack kr-base is visible" in out
    assert out.rstrip().endswith("Next: ns onboard")


def test_before_onboarding_without_base_gives_lead_wording(fresh, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "make_session", lambda p, r: Session(stacks(False)))
    assert doctor.run_doctor(True) == 0
    out = capsys.readouterr().out
    assert "not found in ca-central-1" in out
    assert "ns admin deploy-base" in out and "ask your lead" in out


def test_before_onboarding_missing_git_and_login_fail(fresh, monkeypatch, capsys):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None if name == "git" else "/usr/bin/aws")

    def boom(p, r):
        raise RuntimeError("no creds")

    monkeypatch.setattr(doctor, "make_session", boom)
    assert doctor.run_doctor(True) == 1
    out = capsys.readouterr().out
    assert "[FAIL] git installed" in out and "[FAIL] AWS login" in out
    assert "Fix this first: Install git" in out


def test_before_onboarding_unsupported_region(fresh, monkeypatch, capsys):
    session = Session(stacks(True))
    session.region_name = "mars-1"
    monkeypatch.setattr(doctor, "make_session", lambda p, r: session)
    assert doctor.run_doctor(True) == 1
    assert "[FAIL] AWS Region" in capsys.readouterr().out


def test_corrupt_settings_do_not_run_the_onboarding_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("not json")
    assert doctor.run_doctor(True) == 1
    out = capsys.readouterr().out
    assert "Settings can't be used" in out and "git installed" not in out


# --- Claude failure advice, cost alerts, summary ------------------------------------------------------------


def test_claude_advice_names_console_path_and_mentions_kiro_only_when_set_up():
    _, solo = doctor._bedrock_advice("AccessDeniedException", "p", "ca-central-1")
    assert "Bedrock > Model access" in solo and "Kiro" not in solo
    _, both = doctor._bedrock_advice("AccessDeniedException", "p", "ca-central-1", kiro=True)
    assert "Kiro jobs are not affected" in both
    _, other = doctor._bedrock_advice("Weird", "p", "ca-central-1")
    assert "Kiro" not in other


def test_claude_not_installed_mentions_kiro_only_with_kiro():
    lines = []
    report = lambda level, what, fix=None: lines.append(fix)
    doctor._report_claude({"claude_version": ""}, ("claude",), report)
    doctor._report_claude({"claude_version": ""}, ("claude", "kiro"), report)
    assert "Kiro" not in lines[0] and "Kiro jobs are not affected" in lines[1]


def cost_cfg():
    return config.Config(profile=None, region="ca-central-1", prefix="kr", developer="a", github_user="a",
                         bucket="b", runtime_arn="arn", stack="kr-a")


def test_cost_alerts_warn_on_inactive_tag_and_pending_subscription():
    clients = {
        "cloudformation": Client(describe_stack_resource={"StackResourceDetail": {"PhysicalResourceId": "arn:topic"}}),
        "ce": Client(list_cost_allocation_tags={"CostAllocationTags": [{"TagKey": "Owner", "Status": "Inactive"}]}),
        "sns": Client(list_subscriptions_by_topic={"Subscriptions": [
            {"SubscriptionArn": "PendingConfirmation", "Endpoint": "a@example.com"}]}),
    }
    lines = []
    doctor._check_cost_alerts(Session(clients), cost_cfg(), lambda level, what, fix=None: lines.append((level, what)))
    assert [level for level, _ in lines] == ["warn", "warn"]
    assert "Owner cost allocation tag" in lines[0][1] and "a@example.com" in lines[1][1]


def test_cost_alerts_quiet_when_active_confirmed_or_unreadable():
    clients = {
        "cloudformation": Client(describe_stack_resource={"StackResourceDetail": {"PhysicalResourceId": "arn:topic"}}),
        "ce": Client(list_cost_allocation_tags={"CostAllocationTags": []}),
        "sns": Client(list_subscriptions_by_topic={"Subscriptions": [
            {"SubscriptionArn": "arn:aws:sns:x:1:t:abc", "Endpoint": "a@example.com"}]}),
    }
    lines = []
    report = lambda level, what, fix=None: lines.append(what)
    doctor._check_cost_alerts(Session(clients), cost_cfg(), report)
    doctor._check_cost_alerts(Session({"cloudformation": Client(describe_stack_resource=RuntimeError("x"))}),
                              cost_cfg(), report)
    clients["ce"] = Client(list_cost_allocation_tags=RuntimeError("AccessDenied"))
    doctor._check_cost_alerts(Session(clients), cost_cfg(), report)
    assert lines == []


def test_summary_ends_with_next_exec_or_the_first_fix(capsys):
    ok = doctor._Result()
    assert doctor._summary(ok) == 0
    assert capsys.readouterr().out.rstrip().endswith(doctor.NEXT_EXEC)
    assert doctor._summary(ok, quick=True) == 0
    assert "Next: ns exec" in capsys.readouterr().out
    bad = doctor._Result()
    doctor._report("FAIL", "one", "do this", bad)
    doctor._report("FAIL", "two", "then that", bad)
    capsys.readouterr()
    assert doctor._summary(bad) == 1
    assert capsys.readouterr().out.rstrip().endswith("Fix this first: do this")


def test_legacy_folder_line_says_run_ns_migrate(home):
    (home / ".kiro-remote").mkdir()
    (home / ".kiro-remote" / "config.json").write_text("{}")
    line = doctor.settings_folder_line()
    assert "using legacy ~/.kiro-remote, run `ns migrate`" in line
