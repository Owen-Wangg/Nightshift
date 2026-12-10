"""Unit tests for the parts of kr that don't need AWS."""

from __future__ import annotations

import base64
import subprocess
import time
import types
from pathlib import Path

import pytest

from kiro_remote.commands import ExitFilter, exit_status
from kiro_remote.config import JobRecord, KrError, State
from kiro_remote.gitlocal import github_remote_urls, parse_github, repo_spec, snapshot_bundle
from kiro_remote.provisioning import Names, sanitize_name
from kiro_remote.remote import OutputFilter, begin_marker, heredoc, rc_marker, split_script

# ------------------------------------------------------------------ remote shell output


def test_aws_clients_fail_fast_on_a_bad_network():
    from kiro_remote.aws import make_session

    client = make_session(None, "ca-central-1").client("s3")
    assert client.meta.config.connect_timeout == 5
    assert client.meta.config.read_timeout == 60
    assert client.meta.config.retries["total_max_attempts"] == 3


def test_network_errors_get_a_plain_hint():
    import botocore.exceptions as be

    from kiro_remote.aws import login_hint

    hint = login_hint(be.ConnectTimeoutError(endpoint_url="https://example"), None)
    assert hint and "internet connection" in hint
    assert "internet connection" in login_hint(be.ProxyConnectionError(proxy_url="http://p", error="x"), None)
    read_hint = login_hint(be.ReadTimeoutError(endpoint_url="https://example"), None)
    assert "internet connection" not in read_hint and "kr doctor" in read_hint
    assert login_hint(ValueError("other"), None) is None


def test_silent_shell_times_out_with_a_clear_error(monkeypatch):
    import asyncio

    from kiro_remote import remote

    monkeypatch.setattr(remote, "SHELL_TIMEOUT", 0.05)
    with pytest.raises(KrError, match="within 0.05 seconds"):
        asyncio.run(remote._within(asyncio.sleep(5), "open a shell on the runtime"))


def test_output_filter_drops_noise_and_reads_exit_status():
    seen = []
    flt = OutputFilter(seen.append, "tok")
    assert not flt.feed("[agent@localhost /]$ echo __KR_BEG\"\"IN_tok__; cmd\r\n")
    assert not flt.feed(f"{begin_marker('tok')}\r\nhello\r\nwor")
    assert flt.feed(f"ld\r\n\r\n{rc_marker('tok')}3\r\nlogout\r\n")
    assert flt.rc == 3
    assert flt.text == "hello\nworld\n"
    assert "".join(seen) == "hello\nworld\n"


def test_output_filter_handles_marker_split_across_chunks():
    flt = OutputFilter(None, "tok")
    # The marker always follows the blank line printed by the extra `echo`.
    flt.feed(f"{begin_marker('tok')}\nout\n\n__KR_")
    assert flt.rc is None
    assert flt.feed("RC_tok_0\n")
    assert flt.rc == 0 and flt.text == "out\n"


def test_heredoc_keeps_lines_short_and_round_trips():
    data = bytes(range(256)) * 40
    script = heredoc("/tmp/x", data)
    body = script.splitlines()[1:-1]
    assert all(len(line) <= 1000 for line in body)
    assert base64.b64decode("".join(body)) == data


def test_exit_filter_extracts_marker(capsys):
    flt = ExitFilter()
    flt.feed("line one\npartial")
    flt.feed(" line\n\n__KR_EX")
    flt.feed("IT__ 0\n")
    flt.finish()
    assert flt.exit == "0"
    assert capsys.readouterr().out == "line one\npartial line\n\n"


def test_exit_status():
    assert exit_status("0") == 0 and exit_status("7") == 7
    assert exit_status("stopped") == 125 and exit_status("running") == 1


# ------------------------------------------------------------------ names and repos


@pytest.mark.parametrize("url", [
    "https://github.com/example-org/example-app.git", "https://github.com/example-org/example-app", "git@github.com:example-org/example-app.git",
    "ssh://git@github.com/example-org/example-app.git", "https://user@github.com/example-org/example-app.git/", "example-org/example-app",
])
def test_parse_github(url):
    assert parse_github(url) == ("example-org", "example-app")


def test_parse_github_rejects_other_hosts():
    assert parse_github("https://gitlab.com/a/b.git") is None


def test_repo_spec_fork_and_own_repo():
    spec = repo_spec("example-org", "example-app", "jdoe-dev")
    assert spec.fork == "https://github.com/jdoe-dev/example-app.git"
    assert spec.upstream == "https://github.com/example-org/example-app.git"
    assert repo_spec("JDoe-Dev", "notes", "jdoe-dev").fork is None


@pytest.mark.parametrize("raw,expected", [("jane.doe", "jane-doe"), ("Jane_Doe@example.com", "jane-doe-example-com"),
                                          ("123abc", "dev-123abc"), ("a" * 50, "a" * 30)])
def test_sanitize_name(raw, expected):
    assert sanitize_name(raw) == expected


def test_names():
    names = Names("kr", "jane-doe")
    assert names.runtime == "kr_jane_doe"
    assert names.stack == "kr-dev-jane-doe"
    assert names.github_provider == "kr-jane-doe-github"


# ------------------------------------------------------------------ state


def test_state_find_job_by_suffix_and_mode():
    state = State()
    state.add_job(JobRecord("j20261201-000000-aaaa", "s1", "exec", "a/b", "npm test", time.time()))
    state.add_job(JobRecord("j20261201-000001-bbbb", "s1", "run", "a/b", "fix it", time.time()))
    assert state.find_job(None).id.endswith("bbbb")
    assert state.find_job("aaaa").mode == "exec"
    assert state.find_job(None, modes=("exec",)).id.endswith("aaaa")
    with pytest.raises(KrError):
        state.find_job("zzzz")


def test_state_session_freshness():
    state = State()
    assert not state.session_is_fresh(3600)
    state.touch_session("s")
    assert state.session_is_fresh(3600)
    state.session_used -= 3600
    assert not state.session_is_fresh(3600)


# ------------------------------------------------------------------ git snapshots


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repos(tmp_path: Path):
    """An 'upstream' repo and a clone of it with remote-tracking refs, like a developer's checkout."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git("init", "-q", "-b", "main", cwd=upstream)
    git("config", "user.email", "t@example.com", cwd=upstream)
    git("config", "user.name", "t", cwd=upstream)
    (upstream / "a.txt").write_text("one\n")
    git("add", ".", cwd=upstream)
    git("commit", "-q", "-m", "first", cwd=upstream)
    clone = tmp_path / "clone"
    git("clone", "-q", str(upstream), str(clone), cwd=tmp_path)
    git("config", "user.email", "t@example.com", cwd=clone)
    git("config", "user.name", "t", cwd=clone)
    return upstream, clone


def test_snapshot_includes_uncommitted_and_untracked_but_not_ignored(repos, tmp_path):
    upstream, clone = repos
    (clone / ".gitignore").write_text("node_modules/\n")
    git("add", ".gitignore", cwd=clone)
    git("commit", "-q", "-m", "ignore", cwd=clone)        # committed, not pushed
    (clone / "a.txt").write_text("changed\n")            # modified, unstaged
    (clone / "new.txt").write_text("untracked\n")        # untracked
    (clone / "node_modules").mkdir()
    (clone / "node_modules" / "big.js").write_text("x")  # ignored
    status_before = git("status", "--porcelain", cwd=clone)

    snap = snapshot_bundle(clone)
    assert snap.kind == "changes"
    # The developer's checkout is untouched.
    assert git("status", "--porcelain", cwd=clone) == status_before
    assert git("for-each-ref", "refs/kr", cwd=clone) == ""

    # The bundle applies on top of upstream alone (what the runtime fetches from GitHub).
    target = tmp_path / "target"
    git("clone", "-q", "--bare", str(upstream), str(target), cwd=tmp_path)
    git("fetch", "-q", str(snap.path), f"{snap.ref}:refs/kr/test", cwd=target)
    files = git("ls-tree", "-r", "--name-only", "refs/kr/test", cwd=target).splitlines()
    assert sorted(files) == [".gitignore", "a.txt", "new.txt"]
    assert git("show", "refs/kr/test:a.txt", cwd=target) == "changed"
    snap.path.unlink()


def test_snapshot_without_remotes_is_full(tmp_path):
    repo = tmp_path / "solo"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    (repo / "x.txt").write_text("x\n")
    snap = snapshot_bundle(repo)  # no commits at all yet
    assert snap.self_contained
    git("bundle", "verify", str(snap.path), cwd=repo)
    snap.path.unlink()


def test_github_remote_urls(repos):
    _, clone = repos
    git("remote", "add", "upstream", "git@github.com:example-org/example-app.git", cwd=clone)
    git("remote", "add", "fork", "https://github.com/jdoe-dev/example-app", cwd=clone)
    assert github_remote_urls(clone) == ["https://github.com/jdoe-dev/example-app.git",
                                         "https://github.com/example-org/example-app.git"]


def test_shallow_clone_falls_back_to_files(repos, tmp_path):
    upstream, _ = repos
    (upstream / "b.txt").write_text("two\n")
    git("add", ".", cwd=upstream)
    git("commit", "-q", "-m", "second", cwd=upstream)
    shallow = tmp_path / "shallow"
    git("clone", "-q", "--depth", "1", f"file://{upstream.as_posix()}", str(shallow), cwd=tmp_path)
    (shallow / "local.txt").write_text("mine\n")

    snap = snapshot_bundle(shallow, kind="history")
    assert snap.kind == "files"
    # Self-contained: imports into an empty repository, and the commit has no parents.
    target = tmp_path / "empty"
    git("init", "-q", "--bare", str(target), cwd=tmp_path)
    git("fetch", "-q", str(snap.path), f"{snap.ref}:refs/kr/test", cwd=target)
    assert git("rev-list", "--count", "refs/kr/test", cwd=target) == "1"
    assert sorted(git("ls-tree", "-r", "--name-only", "refs/kr/test", cwd=target).splitlines()) == \
        ["a.txt", "b.txt", "local.txt"]
    snap.path.unlink()

def test_output_cannot_forge_the_exit_marker_or_lose_blank_lines():
    flt = OutputFilter(None, "tok")
    flt.feed(f"{begin_marker('tok')}\n\n\nfirst\n__KR_RC__7\n")  # leading blank lines are real output
    assert flt.rc is None
    assert flt.feed(f"\n{rc_marker('tok')}0\n")
    assert flt.rc == 0 and flt.text == "\n\nfirst\n__KR_RC__7\n"


def test_output_filter_keeps_progress_bar_returns_and_split_crlf():
    flt = OutputFilter(None, "tok")
    flt.feed(f"{begin_marker('tok')}\r\n10%\r50%\r")  # bare \r kept; trailing \r waits
    flt.feed("\n100%\r\n")                              # ...and pairs with the next \n
    assert flt.feed(f"\n{rc_marker('tok')}0\n")
    assert flt.text == "10%\r50%\n100%\n"


def test_split_script_stays_under_the_frame_limit_on_line_boundaries():
    script = heredoc("/tmp/x", b"z" * 200_000)
    pieces = split_script(script)
    assert len(pieces) > 1 and "".join(pieces) == script
    assert all(len(piece.encode()) <= 32000 and piece.endswith("\n") for piece in pieces)


def test_oversized_input_gets_a_clear_error():
    from kiro_remote.remote import Remote

    remote = Remote.__new__(Remote)
    with pytest.raises(KrError, match="limit is"):
        remote.run("cat", stdin=b"x" * (600 * 1024))


def test_run_script_sends_commands_as_files_the_shell_cannot_misread(monkeypatch):
    from kiro_remote import remote as r

    sent = []

    async def fake(self, script, flt):
        sent.append(script)
        flt.rc = 0

    monkeypatch.setattr(r.Remote, "_run_script", fake)
    remote = r.Remote.__new__(r.Remote)
    remote._woken = True
    remote.run("echo hi # trailing comment\necho second line " + "x" * 6000)
    remote.run("cat", stdin=b"data # not a comment")
    for script in sent:
        # Whatever the command contains, the interactive shell gets only short single lines.
        assert all(len(line) <= 1100 for line in script.splitlines())
        assert "trailing comment" not in script and "\n>" not in script
    run_line = sent[0].splitlines()[-1]
    assert " bash /tmp/kr-" in run_line and run_line.count("; ") >= 4 and "cat" not in run_line
    assert " < /tmp/kr-" in sent[1].splitlines()[-1]


# ------------------------------------------------------------------ output following


def _run_filter(chunks):
    import contextlib
    import io

    flt = ExitFilter()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        for chunk in chunks:
            flt.feed(chunk)
        flt.finish()
    return flt, out.getvalue()


def test_exit_filter_takes_only_the_final_marker():
    flt, out = _run_filter(["a\n__KR_EXIT__ 0\nb\n__KR_EXIT__ 3\n"])
    assert flt.exit == "3"
    assert out == "a\n__KR_EXIT__ 0\nb\n"
    assert flt.bytes_seen == len(out.encode())


def test_exit_filter_marker_split_and_mid_line_text():
    flt, out = _run_filter(["x __KR_EXIT__ 9 y\n__KR_EX", "IT__ 1\n"])
    assert flt.exit == "1" and out == "x __KR_EXIT__ 9 y\n"
    flt, out = _run_filter(["long line without newline ", "__KR_EXIT__ 0\n", "__KR_EXIT__ 2"])
    assert flt.exit == "2" and out == "long line without newline __KR_EXIT__ 0\n"


def test_exit_status_maps_signals():
    assert exit_status("-15") == 143
    assert exit_status("0") == 0 and exit_status("7") == 7
    assert exit_status("stopped") == 125  # not 1: a script tells a lost job from a failed one


# ------------------------------------------------------------------ state file


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _job(job_id, started=1.0, mode="run"):
    return JobRecord(id=job_id, session="s1", mode=mode, repo=None, summary="x", started=started)


def test_state_save_merges_with_other_processes(state_dir):
    first, second = State.load(), State.load()
    first.add_job(_job("job-a", 1.0))
    first.touch_session("sess-1")
    first.save()
    second.add_job(_job("job-b", 2.0))
    second.save()  # must not lose job-a, nor reset the session it never touched
    merged = State.load()
    assert [job.id for job in merged.jobs] == ["job-a", "job-b"]
    assert merged.session == "sess-1"
    assert not list(state_dir.glob("*.tmp")) and not (state_dir / "state.lock").exists()


def test_stopped_session_is_not_resurrected(state_dir):
    stale = State.load()
    live = State.load()
    live.touch_session("sess-1")
    live.save()
    stopper = State.load()
    stopper.forget_session("sess-1")
    stopper.save()
    stale.touch_session("sess-1")  # another process still thinking it's current
    stale.save()
    assert State.load().session is None


def test_state_survives_corrupt_and_odd_files(state_dir):
    (state_dir / "state.json").write_text("{not json")
    assert State.load().jobs == []
    assert (state_dir / "state.json.bad").exists()
    (state_dir / "state.json").write_text(
        '{"jobs": [{"id": "j1", "session": "s", "mode": "run", "repo": null, "summary": "", '
        '"started": 1, "future_field": 1}, {"id": "broken"}]}')
    assert [job.id for job in State.load().jobs] == ["j1"]


def test_corrupt_config_is_a_clear_error(state_dir):
    from kiro_remote.config import Config

    (state_dir / "config.json").write_text("")
    with pytest.raises(KrError, match="corrupt"):
        Config.load()


def test_stale_lock_is_broken(state_dir):
    import os

    lock = state_dir / "state.lock"
    lock.write_text("")
    os.utime(lock, (time.time() - 120, time.time() - 120))
    state = State.load()
    state.add_job(_job("j", 1.0))
    state.save()
    assert [job.id for job in State.load().jobs] == ["j"]


def test_find_job_is_strict_about_ambiguity_and_kinds():
    state = State(jobs=[_job("20260101-aaaa1111", 1.0), _job("20260102-bbbb1111", 2.0),
                        _job("20260103-cccc2222", 3.0, mode="exec")])
    assert state.find_job(None).id.endswith("2222")
    assert state.find_job("aaaa1111").started == 1.0
    with pytest.raises(KrError, match="more than one"):
        state.find_job("1111")
    with pytest.raises(KrError, match="empty"):
        state.find_job("")
    with pytest.raises(KrError, match="can't be resumed"):
        state.find_job("2222", modes=("run", "resume"))
    with pytest.raises(KrError, match="No job"):
        state.find_job("zzzz")


# ------------------------------------------------------------------ git and CLI


def test_parallel_snapshots_use_distinct_names(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    (repo / "x.txt").write_text("x\n")
    one, two = snapshot_bundle(repo), snapshot_bundle(repo)
    assert one.path != two.path and one.ref != two.ref
    one.path.unlink()
    two.path.unlink()


def test_non_ascii_repo_path(tmp_path):
    from kiro_remote.gitlocal import repo_root

    repo = tmp_path / "プロジェクト-é"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    (repo / "ファイル.txt").write_text("x\n")
    assert repo_root(repo).name == "プロジェクト-é"
    snap = snapshot_bundle(repo)
    git("bundle", "verify", str(snap.path), cwd=repo)
    snap.path.unlink()


def test_repo_root_errors_are_accurate(tmp_path, monkeypatch):
    from kiro_remote import gitlocal

    with pytest.raises(KrError, match="isn't a git repository") as info:
        gitlocal.repo_root(tmp_path)
    assert "--repo" not in str(info.value)
    with pytest.raises(KrError, match="isn't a directory"):
        gitlocal.repo_root(tmp_path / "missing")
    monkeypatch.setattr(gitlocal.shutil, "which", lambda name: None)
    with pytest.raises(KrError, match="git isn't installed"):
        gitlocal.repo_root(tmp_path)


def test_resume_accepts_options_between_positionals(monkeypatch):
    from kiro_remote import cli, commands

    calls = []
    monkeypatch.setattr(commands, "Context", lambda *a: object())
    monkeypatch.setattr(commands, "cmd_resume", lambda ctx, *rest: calls.append(rest) or 0)
    assert cli.main(["resume", "ab12", "--bg", "do more"]) == 0
    assert cli.main(["resume", "do more"]) == 0
    assert calls == [("ab12", "do more", None, True, False), (None, "do more", None, False, False)]


def test_fan_passes_its_options_to_cmd_fan(monkeypatch):
    from kiro_remote import cli, commands

    calls = []
    monkeypatch.setattr(commands, "Context", lambda *a: object())
    monkeypatch.setattr(commands, "cmd_fan", lambda ctx, *rest: calls.append(rest) or 0)
    assert cli.main(["fan", "p.txt", "--repo", "o/r", "--base", "dev", "--max-jobs", "12"]) == 0
    assert cli.main(["fan", "p.txt"]) == 0
    assert calls == [("p.txt", "o/r", "dev", None, False, 12, False), ("p.txt", None, None, None, False, 8, False)]


def test_empty_prompts_are_rejected():
    from kiro_remote.commands import cmd_resume, cmd_run

    with pytest.raises(KrError, match="empty"):
        cmd_run(None, "  \n", None, None, None, False, False)
    with pytest.raises(KrError, match="empty"):
        cmd_resume(None, None, "", None, False)


# ------------------------------------------------------------------ framed logs


def _frame(position, data: bytes) -> str:
    import zlib

    return f"__KR_BLK__ {position} {zlib.crc32(data):08x} {base64.b64encode(data).decode()}\n"


def test_framed_reader_prints_verified_blocks_and_reads_the_end(capsys):
    from kiro_remote.commands import FramedReader

    reader = FramedReader()
    text = "héllo wörld\n".encode()
    reader.feed(_frame(0, text[:2]) + "warning from python\n" + _frame(2, text[2:]))
    reader.feed(f"__KR_END__ {len(text)} 3\n")
    assert capsys.readouterr().out == "héllo wörld\n"
    assert reader.exit == "3" and reader.position == len(text)
    assert "warning from python" in reader.noise


def test_framed_reader_reassembles_multibyte_characters_split_across_blocks(capsys):
    from kiro_remote.commands import FramedReader

    data = "日本語\n".encode()
    reader = FramedReader()
    reader.feed(_frame(0, data[:4]) + _frame(4, data[4:]))
    assert capsys.readouterr().out == "日本語\n"


@pytest.mark.parametrize("bad", [
    _frame(5, b"skipped ahead"),                              # a block went missing
    _frame(0, b"x").replace("__KR_BLK__ 0 ", "__KR_BLK__ 0 f"),  # checksum no longer matches
    "__KR_BLK__ 0 00000000 !!!not-base64!!!\n",
    "__KR_END__ 99 0\n",                                      # ended before the bytes arrived
])
def test_framed_reader_rejects_gaps_and_damage(bad, capsys):
    from kiro_remote.commands import Desync, FramedReader

    with pytest.raises(Desync):
        FramedReader().feed(bad)
    assert capsys.readouterr().out == ""


class _FakeRemote:
    """Serves a job log in framed blocks, dropping or corrupting the stream on request."""

    def __init__(self, log: bytes, faults):
        self.log, self.faults, self.commands = log, list(faults), []

    def run(self, command, on_text=None, **_):
        import re

        self.commands.append(command)
        start = int(re.search(r"--from (\d+)", command).group(1))
        fault = self.faults.pop(0) if self.faults else None
        frames, pos = [], start
        while pos < len(self.log):
            frames.append(_frame(pos, self.log[pos:pos + 10]))
            pos += 10
        frames.append(f"__KR_END__ {len(self.log)} 0\n")
        if fault == "lose-a-block":
            del frames[1]
        elif fault == "drop":
            on_text("".join(frames[:2]))
            raise KrError("The connection to the runtime closed before the command finished.")
        on_text("".join(frames))
        return 0, ""


def test_follow_recovers_from_drops_and_lost_blocks_without_gaps_or_repeats(capsys):
    from kiro_remote.commands import follow

    log = ("".join(f"line {i}\n" for i in range(30)) + "__KR_EXIT__ 9\n").encode()
    remote = _FakeRemote(log, ["drop", "lose-a-block", "drop", None])
    assert follow(remote, "job-1") == "0"
    assert capsys.readouterr().out.encode() == log  # a job's own marker text is just output
    assert len(remote.commands) == 4 and "--from 0" in remote.commands[0]


def test_follow_falls_back_for_runtimes_without_framed_logs(monkeypatch, capsys):
    from kiro_remote import commands

    class OldRuntime:
        def run(self, command, on_text=None, **_):
            if "--framed" in command:
                on_text("usage: kr-remote logs\nkr-remote: error: unrecognized arguments: --framed\n")
            else:
                on_text("old output\n\n__KR_EXIT__ 0\n")
            return 0, ""

    assert commands.follow(OldRuntime(), "job-1") == "0"
    assert capsys.readouterr().out == "old output\n\n"  # the old stream adds a blank line before its marker

def test_exec_sends_the_folder_you_are_in(tmp_path, monkeypatch):
    from kiro_remote.commands import _subdir

    (tmp_path / "web" / "src").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "web" / "src")
    assert _subdir(tmp_path) == "web/src"
    monkeypatch.chdir(tmp_path)
    assert _subdir(tmp_path) is None
    monkeypatch.chdir(tmp_path.parent)
    assert _subdir(tmp_path) is None

def test_waking_a_session_retries_when_another_command_is_waking_it(monkeypatch):
    from botocore.exceptions import ClientError

    from kiro_remote import remote as r

    busy = ClientError({"Error": {"Code": "RetryableConflictException", "Message": "Session operation in progress"}},
                       "InvokeAgentRuntime")
    outcomes = [busy, busy, {"response": types.SimpleNamespace(read=lambda: b"{}")}]
    sleeps = []

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    session = types.SimpleNamespace(client=lambda *a, **k: FakeClient())
    monkeypatch.setattr(r.time, "sleep", sleeps.append)
    remote = r.Remote(session, "arn:x", "sess")
    remote.wake()
    assert remote._woken and len(sleeps) == 2 and not outcomes


def test_waking_does_not_retry_other_errors_and_gives_up_eventually(monkeypatch):
    from botocore.exceptions import ClientError

    from kiro_remote import remote as r

    def failing(code):
        class FakeClient:
            def invoke_agent_runtime(self, **kwargs):
                raise ClientError({"Error": {"Code": code, "Message": "x"}}, "InvokeAgentRuntime")
        return types.SimpleNamespace(client=lambda *a, **k: FakeClient())

    monkeypatch.setattr(r.time, "sleep", lambda s: None)
    with pytest.raises(ClientError, match="AccessDenied"):
        r.Remote(failing("AccessDeniedException"), "arn:x", "sess").wake()
    clock = iter(range(0, 10_000, 40))
    monkeypatch.setattr(r.time, "monotonic", lambda: next(clock))
    with pytest.raises(ClientError, match="RetryableConflict"):
        r.Remote(failing("RetryableConflictException"), "arn:x", "sess").wake()

def test_framed_reader_shows_a_character_cut_off_at_the_end_of_the_output(capsys):
    from kiro_remote.commands import FramedReader

    data = b"ab" + "é".encode()[:1]
    reader = FramedReader()
    reader.feed(_frame(0, data) + f"__KR_END__ {len(data)} 0\n")
    assert capsys.readouterr().out == "ab\ufffd"


def test_protect_tests_flag_reaches_run_resume_and_fan(monkeypatch):
    from kiro_remote import cli, commands

    calls = {}
    monkeypatch.setattr(commands, "Context", lambda *a: object())
    monkeypatch.setattr(commands, "cmd_run", lambda ctx, *rest: calls.setdefault("run", []).append(rest) or 0)
    monkeypatch.setattr(commands, "cmd_resume", lambda ctx, *rest: calls.setdefault("resume", []).append(rest) or 0)
    monkeypatch.setattr(commands, "cmd_fan", lambda ctx, *rest: calls.setdefault("fan", []).append(rest) or 0)
    assert cli.main(["run", "x", "--protect-tests"]) == 0
    assert cli.main(["run", "x"]) == 0
    assert cli.main(["resume", "ab12", "--protect-tests", "more"]) == 0
    assert cli.main(["fan", "p.txt", "--protect-tests"]) == 0
    assert [call[-1] for call in calls["run"]] == [True, False]
    assert calls["resume"][0][-1] is True
    assert calls["fan"][0][-1] is True


def test_protect_tests_takes_no_value():
    from kiro_remote import cli

    with pytest.raises(SystemExit):
        cli.main(["run", "x", "--protect-tests=maybe"])


@pytest.mark.parametrize("text", ["owner/name.git", "https://github.com/owner/name.git", "owner/name"])
def test_parse_github_strips_dot_git(text):
    assert parse_github(text) == ("owner", "name")


@pytest.mark.parametrize("text", ["owner/.git", "owner/.", "owner/..", "owner/...", "./name", "../name"])
def test_parse_github_rejects_dot_only_names(text):
    assert parse_github(text) is None


def test_state_load_retries_a_permission_error_and_keeps_the_file(tmp_path, monkeypatch):
    from kiro_remote import config

    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text('{"session": "s", "jobs": []}', encoding="utf-8")
    real = Path.read_text
    calls = []

    def flaky(self, *a, **k):
        if self.name == "state.json" and len(calls) < 2:
            calls.append(1)
            raise PermissionError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", flaky)
    monkeypatch.setattr(config.time, "sleep", lambda s: None)
    assert config.State.load().session == "s" and len(calls) == 2


def test_state_load_does_not_move_the_file_aside_on_a_persistent_permission_error(tmp_path, monkeypatch):
    from kiro_remote import config

    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    (tmp_path / "state.json").write_text('{"session": "s", "jobs": []}', encoding="utf-8")

    def locked(self, *a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setattr(config.time, "sleep", lambda s: None)
    assert config.State.load().session is None
    assert (tmp_path / "state.json").exists() and not (tmp_path / "state.json.bad").exists()


def test_file_lock_writes_a_token_and_leaves_a_lock_that_another_process_took_over(tmp_path):
    from kiro_remote.config import file_lock

    lock = tmp_path / "x.lock"
    with file_lock(lock):
        assert lock.read_text()
        lock.write_text("another-process")  # a stale-lock breaker handed the lock to someone else
    assert lock.read_text() == "another-process"  # we must not delete their live lock


def test_file_lock_breaks_a_stale_lock_but_not_one_whose_token_changed(tmp_path, monkeypatch):
    import os
    import time

    from kiro_remote import config

    lock = tmp_path / "x.lock"
    lock.write_text("dead")
    old = time.time() - 100
    os.utime(lock, (old, old))
    with config.file_lock(lock, stale=30):
        assert lock.read_text() != "dead"
    assert not lock.exists()
    # The holder changed between the two reads: the new live lock survives.
    lock.write_text("dead")
    os.utime(lock, (old, old))
    reads = iter(["dead"])
    real = config._lock_token

    def swapped(path):
        value = real(path)
        if next(reads, None) == "dead":
            path.write_text("live")  # another process re-created the lock right after we read it
        return value

    monkeypatch.setattr(config, "_lock_token", swapped)
    with pytest.raises(KrError), config.file_lock(lock, stale=30, timeout=0.2):
        pass
    assert lock.read_text() == "live"


def test_discard_job_removes_it_from_the_saved_state(tmp_path, monkeypatch):
    from kiro_remote.config import JobRecord, State

    monkeypatch.setenv("KR_CONFIG_DIR", str(tmp_path))
    state = State()
    for n in (1, 2):
        state.add_job(JobRecord(id=f"j{n}", session="s", mode="run", repo=None, summary="", started=n))
    state.save()
    state.discard_job("j1")
    assert [j.id for j in State.load().jobs] == ["j2"]


def test_login_hint_covers_rejected_credentials():
    import botocore.exceptions as be

    from kiro_remote.aws import login_hint

    rejected = be.ClientError({"Error": {"Code": "UnrecognizedClientException", "Message": "bad"}}, "Op")
    assert "rejected your credentials" in login_hint(rejected, "p")
    assert "rejected your credentials" in login_hint(be.PartialCredentialsError(provider="env", cred_var="x"), "p")


@pytest.mark.parametrize("code", ["InvalidAccessKeyId", "SignatureDoesNotMatch", "InvalidSignatureException", "AuthFailure"])
def test_login_hint_recognises_bad_access_keys_from_s3(code):
    from botocore.exceptions import ClientError

    from kiro_remote.aws import login_hint

    hint = login_hint(ClientError({"Error": {"Code": code, "Message": "m"}}, "GetObject"), "dev")
    assert hint and "rejected your credentials" in hint
