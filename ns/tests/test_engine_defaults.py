"""Claude is the default engine; kiro is optional at onboard, in ns keys and in ns doctor."""

from __future__ import annotations

import json

import pytest
from test_doctor import env, healthy_report, remote, run  # noqa: F401  (fixtures)
from test_provisioning import onboarding, saved_config, session_with  # noqa: F401  (fixtures and helpers)

from nightshift import config
from nightshift import provisioning as p
from nightshift.config import Config, NsError

REAL_PROMPT_KEYS = p._prompt_keys


def write_config(tmp_path, **extra):
    base = {"profile": None, "region": "ca-central-1", "prefix": "ns", "developer": "jane-doe",
            "github_user": "jane", "bucket": "bkt", "runtime_arn": "arn:x:runtime/rt-1", "stack": "s"}
    (tmp_path / "config.json").write_text(json.dumps({**base, **extra}))


@pytest.fixture
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setenv("NS_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("NS_ENGINE", raising=False)
    return tmp_path


# ------------------------------------------------------------------ default and one-time notice


def test_resolution_order_flag_env_saved_default(cfgdir, monkeypatch):
    write_config(cfgdir)
    assert config.default_engine() == ("claude", "built-in default")
    write_config(cfgdir, engine="kiro")
    assert config.resolve_engine(None) == "kiro"
    monkeypatch.setenv("NS_ENGINE", "claude")
    assert config.resolve_engine(None) == "claude" and config.default_engine()[1] == "$NS_ENGINE"
    assert config.resolve_engine("kiro") == "kiro"


def test_notice_is_shown_once_on_stderr_and_remembered(cfgdir, capsys):
    write_config(cfgdir)
    assert config.resolve_engine(None) == "claude"
    err = capsys.readouterr().err
    assert "default engine is now claude" in err and "ns engine kiro" in err
    assert json.loads((cfgdir / "config.json").read_text())["engine_notice_shown"] is True
    assert config.resolve_engine(None) == "claude"
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("saved, env_engine", [("kiro", None), (None, "kiro"), ("claude", None)])
def test_no_notice_when_the_user_chose_an_engine(cfgdir, monkeypatch, capsys, saved, env_engine):
    write_config(cfgdir, **({"engine": saved} if saved else {}))
    if env_engine:
        monkeypatch.setenv("NS_ENGINE", env_engine)
    config.resolve_engine(None)
    config.resolve_engine("claude")
    assert capsys.readouterr().err == ""


def test_no_notice_and_no_crash_without_settings(cfgdir, capsys):
    assert config.resolve_engine(None) == "claude"
    assert capsys.readouterr().err == "" and not (cfgdir / "config.json").exists()


def test_old_job_records_without_an_engine_stay_kiro(cfgdir):
    (cfgdir / "state.json").write_text(json.dumps({"jobs": [
        {"id": "j1", "session": "s", "mode": "run", "repo": None, "summary": "x", "started": 1.0}]}))
    assert config.State.load().jobs[0].engine == "kiro"


def test_developer_engines_of_an_old_config_is_both():
    cfg = Config(None, "r", "ns", "d", "g", "b", "arn", "s")
    assert config.developer_engines(cfg) == ("claude", "kiro")
    cfg.engines = ["claude"]
    assert config.developer_engines(cfg) == ("claude",)


# ------------------------------------------------------------------ choosing engines and keys


def answers(monkeypatch, *given):
    queue = list(given)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0))
    return queue


@pytest.mark.parametrize("typed, expected", [("", ["claude"]), ("claude", ["claude"]), ("kiro", ["kiro"]),
                                             ("both", ["claude", "kiro"]), ("kiro, claude", ["claude", "kiro"])])
def test_choose_engines_prompt(monkeypatch, typed, expected):
    monkeypatch.delenv("NS_ENGINES", raising=False)
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    answers(monkeypatch, typed)
    assert p._choose_engines(None) == expected


def test_choose_engines_default_is_the_previous_choice_and_bad_input_fails(monkeypatch):
    monkeypatch.delenv("NS_ENGINES", raising=False)
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    answers(monkeypatch, "")
    assert p._choose_engines(["claude", "kiro"]) == ["claude", "kiro"]
    answers(monkeypatch, "gpt")
    with pytest.raises(NsError, match="claude, kiro or both"):
        p._choose_engines(None)


def test_env_key_or_env_engines_skip_the_question(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    monkeypatch.setenv("NS_ENGINES", "claude")
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    assert p._choose_engines(None) == ["claude"]
    monkeypatch.setenv("NS_KIRO_API_KEY", "k")
    assert p._choose_engines(None) == ["claude", "kiro"]
    monkeypatch.setenv("NS_ENGINES", "gpt")
    with pytest.raises(NsError, match="NS_ENGINES"):
        p._choose_engines(None)


@pytest.fixture
def secrets(monkeypatch):
    asked = []
    monkeypatch.setattr(p.getpass, "getpass", lambda prompt="": asked.append(prompt) or "")
    monkeypatch.setattr(p, "check_github_token", lambda token, retry="": ("jane", None))
    monkeypatch.setenv("NS_GITHUB_TOKEN", "ghp")
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    return asked


def test_prompt_keys_skip_never_asks_for_kiro(secrets):
    assert REAL_PROMPT_KEYS(None, kiro="skip") == (None, "ghp", "jane", None)
    assert secrets == []


def test_prompt_keys_skip_still_takes_the_env_key(secrets, monkeypatch):
    monkeypatch.setenv("NS_KIRO_API_KEY", "kk")
    assert REAL_PROMPT_KEYS(None, kiro="skip")[0] == "kk"


def test_prompt_keys_optional_keeps_the_stored_key_on_enter(secrets):
    assert REAL_PROMPT_KEYS(None, kiro="optional")[0] is None
    assert len(secrets) == 1 and "Enter keeps" in secrets[0]


def test_prompt_keys_ask_requires_a_key(secrets):
    with pytest.raises(NsError, match="Nothing entered"):
        REAL_PROMPT_KEYS(None, kiro="ask")


def test_github_token_stays_required(secrets, monkeypatch):
    monkeypatch.delenv("NS_GITHUB_TOKEN")
    with pytest.raises(NsError, match="Nothing entered"):
        REAL_PROMPT_KEYS(None, kiro="skip")


# ------------------------------------------------------------------ onboard


@pytest.fixture
def prompts(monkeypatch, onboarding):  # noqa: F811
    """Real _choose_engines, with _prompt_keys recording what it was told about kiro."""
    seen = []
    monkeypatch.delenv("NS_ENGINES", raising=False)
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    monkeypatch.setattr(p, "_prompt_keys", lambda hint, kiro="ask", retry="": seen.append(kiro) or (
        None if kiro in ("skip", "optional") else "kk", "gh", "jane", None))
    onboarding["seen"] = seen
    return onboarding


def test_onboard_claude_only_skips_the_kiro_key(prompts, monkeypatch):
    answers(monkeypatch, "")
    assert p.cmd_onboard(None, None, "ns", None, None, None, False) == 0
    assert prompts["seen"] == ["skip"] and prompts["stored"] == [(None, "gh")]
    cfg = Config.load()
    assert cfg.engines == ["claude"] and cfg.engine is None and cfg.engine_notice_shown is True


def test_onboard_with_kiro_asks_for_the_key(prompts, monkeypatch):
    answers(monkeypatch, "both")
    p.cmd_onboard(None, None, "ns", None, None, None, False)
    assert prompts["seen"] == ["ask"] and prompts["stored"] == [("kk", "gh")]
    assert Config.load().engines == ["claude", "kiro"]


def test_reonboard_keeps_engines_kiro_key_and_saved_engine(prompts, monkeypatch, tmp_path):
    saved_config(engines=["claude", "kiro"], engine="kiro", idle_timeout=1200).save()
    answers(monkeypatch, "")
    p.cmd_onboard(None, None, "ns", None, None, None, False)
    assert prompts["seen"] == ["optional"] and prompts["stored"] == [(None, "gh")]
    cfg = Config.load()
    assert cfg.engines == ["claude", "kiro"] and cfg.engine == "kiro"


def test_reonboard_of_an_old_config_keeps_the_kiro_key(prompts, monkeypatch):
    saved_config().save()  # no engines key: an older ns
    answers(monkeypatch, "")
    p.cmd_onboard(None, None, "ns", None, None, None, False)
    assert prompts["seen"] == ["optional"]
    assert Config.load().engines == ["claude", "kiro"]


# ------------------------------------------------------------------ ns keys


@pytest.fixture
def keys(monkeypatch, cfgdir):
    calls = {"modes": [], "stored": []}
    monkeypatch.delenv("NS_KIRO_API_KEY", raising=False)
    monkeypatch.setattr(p, "make_session", lambda *a: session_with())
    monkeypatch.setattr(p, "_prompt_keys", lambda hint, kiro="ask", retry="": calls["modes"].append(kiro) or (
        "kk" if kiro == "ask" else None, "t", "jane", None))
    monkeypatch.setattr(p, "store_keys", lambda *a: calls["stored"].append(a[2:]))
    return calls


def test_keys_for_a_claude_only_developer_offers_kiro_and_can_decline(keys, monkeypatch):
    saved_config(engines=["claude"]).save()
    answers(monkeypatch, "n")
    assert p.cmd_keys(None, None) == 0
    assert keys["modes"] == ["skip"] and keys["stored"] == [(None, "t")]
    assert Config.load().engines == ["claude"]


def test_keys_can_add_kiro_later(keys, monkeypatch):
    saved_config(engines=["claude"]).save()
    answers(monkeypatch, "y")
    p.cmd_keys(None, None)
    assert keys["modes"] == ["ask"] and keys["stored"] == [("kk", "t")]
    assert Config.load().engines == ["claude", "kiro"]


def test_keys_for_a_kiro_developer_keeps_the_key_on_enter(keys, monkeypatch):
    saved_config(engines=["kiro"]).save()
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    p.cmd_keys(None, None)
    assert keys["modes"] == ["optional"]


# ------------------------------------------------------------------ doctor


def doctor_out(env, remote, capsys, engines, **extra):  # noqa: F811
    cfg = Config.load()
    cfg.engines = engines
    cfg.save()
    remote["report"] = healthy_report(**extra)
    code = run(quick=False)
    return code, capsys.readouterr().out


def test_doctor_claude_only_is_healthy_without_a_kiro_key(env, remote, capsys):  # noqa: F811
    code, out = doctor_out(env, remote, capsys, ["claude"], kiro_key=False)
    assert code == 0
    assert "[ok  ] Claude engine: Claude Code 2.1.0" in out
    assert "[ok  ] Claude engine access: Bedrock profile us.anthropic.claude-sonnet-5-5" in out
    assert "[info] Kiro engine: not set up" in out and "ns keys" in out
    assert "FAIL" not in out


def test_doctor_kiro_engine_without_key_fails_naming_the_engine(env, remote, capsys):  # noqa: F811
    code, out = doctor_out(env, remote, capsys, ["claude", "kiro"], kiro_key=False, kiro_key_error="No key.")
    assert code == 1
    assert "[FAIL] Kiro API key (kiro-api-key in Token Vault) is missing" in out and "No key." in out


def test_doctor_claude_access_denied_fails_and_names_the_engine(env, remote, capsys):  # noqa: F811
    code, out = doctor_out(env, remote, capsys, ["claude"], claude_access=False, claude_access_error="AccessDeniedException")
    assert code == 1
    assert "[FAIL] Claude engine access: Bedrock profile us.anthropic.claude-sonnet-5-5 in ca-central-1 not usable (AccessDeniedException)" in out
    assert "Bedrock > Model access" in out and "Kiro jobs are not affected" not in out  # Kiro is not set up


def test_doctor_kiro_only_developer_gets_info_for_a_missing_claude(env, remote, capsys):  # noqa: F811
    report = healthy_report()
    for key in ("claude_version", "claude_access", "claude_profile"):
        report.pop(key)
    remote["report"] = report
    cfg = Config.load()
    cfg.engines = ["kiro"]
    cfg.save()
    assert run(quick=False) == 0
    out = capsys.readouterr().out
    assert "[info] Claude engine: this runtime image doesn't report on Claude Code" in out
    assert "[ok  ] Kiro engine: API key in Token Vault" in out


def test_doctor_old_config_checks_both_engines(env, remote, capsys):  # noqa: F811
    remote["report"] = healthy_report(claude_version=None)
    assert run(quick=False) == 1
    out = capsys.readouterr().out
    assert "[FAIL] Claude engine: Claude Code is not installed" in out
    assert "[ok  ] Kiro engine: API key in Token Vault" in out


# ------------------------------------------------------------------ gen2: one engine set up is the default


def test_the_only_engine_set_up_is_the_default(cfgdir, capsys):
    write_config(cfgdir, engines=["kiro"], engine_notice_shown=True)
    assert config.resolve_engine(None) == "kiro"
    assert config.default_engine()[0] == "kiro"
    write_config(cfgdir, engines=["claude", "kiro"])
    assert config.default_engine() == ("claude", "built-in default")
    write_config(cfgdir, engines=["kiro"], engine="claude")
    assert config.default_engine()[0] == "claude"  # a saved choice still wins
    write_config(cfgdir, engines=["kiro"])
    assert config.default_engine()[0] == "kiro"
    capsys.readouterr()


def test_the_flag_and_env_still_override_the_only_engine(cfgdir, monkeypatch):
    write_config(cfgdir, engines=["kiro"])
    assert config.resolve_engine("claude") == "claude"
    monkeypatch.setenv("NS_ENGINE", "claude")
    assert config.resolve_engine(None) == "claude"
