"""kr whoami, cancel, status filters, completion and the local-change preflight."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from kiro_remote import cli, extras
from kiro_remote import commands as c
from kiro_remote.config import KrError


def fake_ctx(session="sess-abcdef123456", jobs=()):
    cfg = SimpleNamespace(developer="ann", github_user="ann-gh", profile="saved", region="ca-central-1",
                          prefix="kr", stack="kr-dev-ann", bucket="bkt", runtime_arn="arn:rt", idle_timeout=3600)
    state = SimpleNamespace(session=session, stopped=set(), jobs=list(jobs),
                            find_job=lambda ref: jobs[-1])
    return SimpleNamespace(cfg=cfg, state=state)


# ------------------------------------------------------------------ whoami


def test_whoami_prints_config_and_env_override(monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "other")
    assert extras.cmd_whoami(fake_ctx()) == 0
    out = capsys.readouterr().out
    assert "ann-gh" in out and "kr-dev-ann" in out and "...123456" in out
    assert "overrides the saved profile 'saved'" in out


def test_whoami_without_session(monkeypatch, capsys):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    extras.cmd_whoami(fake_ctx(session=None))
    out = capsys.readouterr().out
    assert "(none)" in out and "saved" in out


def test_cli_routes_whoami(monkeypatch):
    seen = []
    monkeypatch.setattr(c, "Context", lambda profile, region: "CTX")
    monkeypatch.setattr(extras, "cmd_whoami", lambda ctx: seen.append(ctx) or 0)
    assert cli.main(["whoami"]) == 0 and seen == ["CTX"]


# ------------------------------------------------------------------ cancel


def test_cancel_script_rejects_bad_job_id():
    with pytest.raises(KrError):
        extras.cancel_script("x; rm -rf /")


@pytest.mark.skipif(sys.platform == "win32", reason="needs sh and /proc")
def test_cancel_script_terminates_only_the_matching_runner(tmp_path):
    job = "j20260101-000000-abcd"
    other = "j20260101-000000-zzzzzz"
    sleeper = "import time; time.sleep(60)"
    mine = subprocess.Popen([sys.executable, "-c", sleeper, "kr-remote", "_run", job])
    theirs = subprocess.Popen([sys.executable, "-c", sleeper, "kr-remote", "_run", other])
    try:
        (tmp_path / job).mkdir()
        (tmp_path / job / "pid").write_text(f"{mine.pid} boot")
        out = subprocess.run(["sh", "-c", extras.cancel_script(job, str(tmp_path))], check=False, capture_output=True,
                             text=True, timeout=20).stdout
        assert "KR_CANCELLED" in out
        assert mine.wait(timeout=10) != 0
        assert theirs.poll() is None
        # A pid file pointing at a process that is not this job's runner is left alone.
        (tmp_path / job / "pid").write_text(f"{theirs.pid} boot")
        out = subprocess.run(["sh", "-c", extras.cancel_script(job, str(tmp_path))], check=False, capture_output=True,
                             text=True, timeout=20).stdout
        assert "KR_NOT_RUNNING" in out and theirs.poll() is None
    finally:
        for proc in (mine, theirs):
            proc.kill()
            proc.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="needs sh")
def test_cancel_script_reports_finished_job(tmp_path):
    (tmp_path / "job1").mkdir()
    (tmp_path / "job1" / "exit_code").write_text("0")
    out = subprocess.run(["sh", "-c", extras.cancel_script("job1", str(tmp_path))], check=False, capture_output=True,
                         text=True, timeout=20).stdout
    assert "KR_FINISHED" in out


class _Remote:
    def __init__(self, out):
        self.out, self.commands = out, []

    def run(self, command, **kwargs):
        self.commands.append(command)
        return 0, self.out


def _cancel_ctx(monkeypatch, out, ended=False):
    job = SimpleNamespace(id="j20260101-000000-abcd", session="s1")
    ctx = fake_ctx(jobs=[job])
    remote = _Remote(out)

    class Tool:
        def __enter__(self):
            return remote

        def __exit__(self, *exc):
            return False

    ctx.tool_session = lambda preferred=None: Tool()
    from kiro_remote import sessions

    monkeypatch.setattr(sessions, "session_ended", lambda *a: ended)
    return ctx, remote


def test_cancel_sends_the_script_and_reports(monkeypatch, capsys):
    ctx, remote = _cancel_ctx(monkeypatch, "KR_CANCELLED\n")
    assert extras.cmd_cancel(ctx, None) == 0
    assert "j20260101-000000-abcd" in remote.commands[0] and "SIGTERM" in capsys.readouterr().err


def test_cancel_does_not_wake_an_ended_session(monkeypatch, capsys):
    ctx, remote = _cancel_ctx(monkeypatch, "", ended=True)
    assert extras.cmd_cancel(ctx, "abcd") == 0
    assert remote.commands == [] and "session has ended" in capsys.readouterr().err


def test_cancel_unknown_output_is_an_error(monkeypatch):
    ctx, _ = _cancel_ctx(monkeypatch, "boom")
    with pytest.raises(KrError):
        extras.cmd_cancel(ctx, None)


def test_cli_routes_cancel(monkeypatch):
    seen = []
    monkeypatch.setattr(c, "Context", lambda profile, region: "CTX")
    monkeypatch.setattr(extras, "cmd_cancel", lambda ctx, job: seen.append(job) or 0)
    assert cli.main(["cancel", "ab12"]) == 0 and seen == ["ab12"]


# ------------------------------------------------------------------ status filters

TABLE = [
    "JOB    STATE        MODE     AGE  REPO                     SUMMARY",
    "aaaa   running      run       3m  o/r                      one",
    "bbbb   exit 0       exec      1h  o/r                      two",
    "cccc   exit 1       run       2h  o/r                      three",
    "dddd   stopped      run       5h  o/r                      four",
    "eeee   stale        run       5h  o/r                      five",
]


def test_filter_running_and_failed():
    kept, n = extras.filter_status_lines(TABLE, True, False)
    assert n == 1 and "aaaa" in kept[1] and len(kept) == 2
    kept, n = extras.filter_status_lines(TABLE, False, True)
    assert n == 2 and [line[:4] for line in kept[1:]] == ["cccc", "dddd"]
    kept, n = extras.filter_status_lines(TABLE, True, True)
    assert n == 3


def test_filter_keeps_non_table_lines():
    kept, _ = extras.filter_status_lines([*TABLE, "", "Current session ...abc is probably still running."],
                                         True, False)
    assert kept[-1].startswith("Current session")


def test_status_filter_prints_only_matches(monkeypatch, capsys):
    monkeypatch.setattr(c, "cmd_status", lambda ctx: print("\n".join(TABLE)) or 0)
    assert extras.cmd_status(None, failed=True) == 0
    out = capsys.readouterr().out
    assert "cccc" in out and "aaaa" not in out and "JOB" in out


def test_status_filter_no_match_says_so(monkeypatch, capsys):
    monkeypatch.setattr(c, "cmd_status", lambda ctx: print("\n".join(TABLE[:3])) or 0)
    extras.cmd_status(None, failed=True)
    captured = capsys.readouterr()
    assert "JOB" not in captured.out and "No failed jobs" in captured.err


def test_status_without_filter_is_plain(monkeypatch):
    monkeypatch.setattr(c, "cmd_status", lambda ctx: 7)
    assert extras.cmd_status(None) == 7


def test_cli_status_flags(monkeypatch):
    seen = []
    monkeypatch.setattr(c, "Context", lambda profile, region: "CTX")
    monkeypatch.setattr(extras, "cmd_status", lambda ctx, running, failed: seen.append((running, failed)) or 0)
    cli.main(["status", "--running"])
    cli.main(["status", "--failed"])
    assert seen == [(True, False), (False, True)]


# ------------------------------------------------------------------ completion


def test_completion_script_lists_commands_and_options():
    script = extras.completion_script("bash", {"run": ["--bg", "--repo"], "stop": ["--all"]})
    assert 'compgen -W "run stop"' in script and 'run) opts="--bg --repo"' in script
    assert "complete -F _kr_complete kr" in script
    assert "bashcompinit" in extras.completion_script("zsh", {})
    with pytest.raises(KrError):
        extras.completion_script("fish", {})


def test_cli_completion_covers_real_commands(capsys):
    assert cli.main(["completion", "bash"]) == 0
    out = capsys.readouterr().out
    for name in ("run", "status", "cancel", "whoami", "completion"):
        assert name in out
    assert 'status) opts="--failed --help --profile --region --running"' in out


# ------------------------------------------------------------------ preflight


def _git(path, *args):
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"],
                        "HOME": str(path)})


@pytest.fixture
def clone(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    _git(tmp_path, "clone", str(remote), str(work))
    (work / "a.txt").write_text("a")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "one")
    _git(work, "push", "-u", "origin", "HEAD:main")
    _git(work, "branch", "--set-upstream-to=origin/main")
    return work


def test_preflight_clean_checkout_is_silent(clone):
    assert extras.local_changes_warning(clone) is None


def test_preflight_dirty_and_unpushed(clone):
    (clone / "a.txt").write_text("changed")
    assert "uncommitted changes" in extras.local_changes_warning(clone)
    _git(clone, "commit", "-am", "two")
    message = extras.local_changes_warning(clone)
    assert "1 unpushed commit(s)" in message and "uncommitted" not in message and "kr exec" in message


def test_preflight_outside_a_repo_is_silent(tmp_path):
    assert extras.local_changes_warning(tmp_path) is None


def test_run_warns_only_without_repo_flag(monkeypatch, capsys):
    monkeypatch.setattr(extras, "local_changes_warning", lambda cwd=None: "WARN")
    monkeypatch.setattr(c, "Context", lambda profile, region: "CTX")
    monkeypatch.setattr(c, "cmd_run", lambda *a, **k: 0)
    cli.main(["run", "do it"])
    assert "WARN" in capsys.readouterr().err
    cli.main(["run", "do it", "--repo", "o/r"])
    assert "WARN" not in capsys.readouterr().err


def test_fan_warns_too(monkeypatch, capsys):
    monkeypatch.setattr(extras, "local_changes_warning", lambda cwd=None: "WARN")
    monkeypatch.setattr(c, "Context", lambda profile, region: "CTX")
    monkeypatch.setattr(c, "cmd_fan", lambda *a, **k: 0)
    cli.main(["fan", "p.txt"])
    assert "WARN" in capsys.readouterr().err


# ------------------------------------------------------------------ fan --timeout


def test_fan_timeout_help_names_the_7h30_limit(capsys):
    with pytest.raises(SystemExit):
        cli.main(["fan", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert "7 h 30 min" in out and "8 hour" not in out


def test_fan_timeout_checked_before_any_aws_work(monkeypatch, capsys):
    def no_context(*a):
        raise AssertionError("Context must not be built")

    monkeypatch.setattr(c, "Context", no_context)
    assert cli.main(["fan", "p.txt", "--timeout", "5"]) == 2
    assert "--stop-when-done" in capsys.readouterr().err
    assert cli.main(["fan", "p.txt", "--stop-when-done", "--timeout", "0"]) == 2
    assert "more than 0" in capsys.readouterr().err


def test_resume_options_have_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["resume", "--help"])
    assert "Start and return" in capsys.readouterr().out
