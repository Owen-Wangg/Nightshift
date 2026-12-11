"""kr exec opens one shell (kr-remote exec-run) instead of three, and falls back on older images."""

from __future__ import annotations

import base64
import io
import json
import sys
import zlib
from pathlib import Path

import pytest
from test_commands import FakeRemote, FakeSnapshot, ctx, use_remote  # noqa: F401  (fixtures and helpers)
from test_durable_results import load_kr_remote  # noqa: F401  (fixture kr_remote)

from kiro_remote import commands as c
from kiro_remote.config import KrError

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="kr-remote runs on Linux")

IMPORT_OK = json.dumps({"ok": True, "commit": "abc", "log": []})
START_OK = json.dumps({"ok": True, "job": "x"})


def block(position: int, data: bytes) -> str:
    return f"__KR_BLK__ {position} {zlib.crc32(data):08x} {base64.b64encode(data).decode()}\n"


def stream(*parts: str) -> str:
    return "".join(parts)


class OneShellRemote(FakeRemote):
    """Answers exec-run by feeding on_text like the WebSocket does; other commands as FakeRemote."""

    def __init__(self, exec_output=None, old_image=False, error=None, **kw):
        super().__init__(**kw)
        self.exec_output = exec_output
        self.error = error
        self.old = old_image
        self.log_runs = 0

    def run(self, command, on_text=None, stdin=None, **kw):
        if "exec-run" in command:
            self.commands.append(command)
            self.stdin.append(stdin)
            if self.old:
                return 2, "usage: kr-remote\nkr-remote: error: argument command: invalid choice: 'exec-run'"
            for piece in self.exec_output:
                on_text(piece)
            if self.error:
                raise self.error
            return 0, ""
        return super().run(command, on_text=on_text, stdin=stdin, **kw)


@pytest.fixture
def setup(ctx, monkeypatch, tmp_path):  # noqa: F811
    c._NO_EXEC_RUN.clear()
    monkeypatch.setattr(c, "repo_root", lambda: Path("."))
    monkeypatch.setattr(c, "_exec_repo", lambda ctx_, root: {"slug": "o/r", "upstream": None, "remotes": []})
    kinds = []
    monkeypatch.setattr(c, "_upload_snapshot",
                        lambda ctx_, root, key, kind: (kinds.append(kind), FakeSnapshot(tmp_path, kind))[1])
    ctx.kinds = kinds
    return ctx


def test_foreground_exec_is_one_shell_and_prints_the_streamed_log(setup, monkeypatch, capsys):
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"hello\n"), block(6, b"bye\n"), "__KR_END__ 10 0\n")
    remote = use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out[:40], out[40:]]))
    assert c.cmd_exec(setup, "true", False, False, [], False) == 0
    captured = capsys.readouterr()
    assert captured.out == "hello\nbye\n"
    assert "Job j" in captured.err and ": true" in captured.err
    assert [cmd.split()[1] for cmd in remote.commands] == ["exec-run"]  # no import-bundle, start or logs shell
    body = json.loads(remote.stdin[0])
    assert body["follow"] is True and body["job"]["command"] == "true" and body["job"]["mode"] == "exec"
    job = setup.state.jobs[-1]
    assert job.mode == "exec" and job.summary == "true" and job.repo == "o/r"


def test_exit_code_comes_from_the_stream(setup, monkeypatch):
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"x\n"), "__KR_END__ 2 3\n")
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out]))
    assert c.cmd_exec(setup, "false", False, False, [], False) == 3


def test_background_exec_asks_for_no_stream_and_returns_after_start(setup, monkeypatch, capsys):
    remote = use_remote(setup, monkeypatch, OneShellRemote(exec_output=[IMPORT_OK + "\n" + START_OK + "\n"]))
    assert c.cmd_exec(setup, "make", True, False, ["out/a"], False) == 0
    assert json.loads(remote.stdin[0])["follow"] is False
    err = capsys.readouterr().err
    assert "Running in the background" in err and "kr fetch out/a" in err
    assert len(remote.commands) == 1 and len(setup.state.jobs) == 1


def test_a_failed_import_tries_the_next_bundle_kind_with_the_same_shell(setup, monkeypatch, capsys):
    bad = json.dumps({"ok": False, "reason": "missing-prerequisites", "detail": "x"})
    good = stream(IMPORT_OK + "\n", START_OK + "\n", "__KR_END__ 0 0\n")

    class Remote(OneShellRemote):
        def run(self, command, on_text=None, stdin=None, **kw):
            self.exec_output = [bad + "\n"] if not self.commands else [good]
            return super().run(command, on_text=on_text, stdin=stdin, **kw)

    remote = use_remote(setup, monkeypatch, Remote())
    assert c.cmd_exec(setup, "true", False, False, [], False) == 0
    assert setup.kinds == ["changes", "history"]
    assert len(remote.commands) == 2 and all("exec-run" in cmd for cmd in remote.commands)
    assert "trying a self-contained one" in capsys.readouterr().err
    assert len(setup.state.jobs) == 1  # only the import that worked was recorded


def test_a_refused_import_leaves_no_record(setup, monkeypatch):
    bad = json.dumps({"ok": False, "reason": "internal", "detail": "boom"})
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[bad + "\n"]))
    with pytest.raises(KrError, match="couldn't import your changes"):
        c.cmd_exec(setup, "true", False, False, [], False)
    assert setup.state.jobs == []


def test_an_older_image_falls_back_to_the_three_shell_path(setup, monkeypatch, capsys):
    follows = []
    monkeypatch.setattr(c, "follow", lambda remote, job_id: follows.append(job_id) or "0")
    remote = OneShellRemote(old_image=True, run_replies=[(0, IMPORT_OK)], json_replies=[{"ok": True}])
    use_remote(setup, monkeypatch, remote)
    assert c.cmd_exec(setup, "true", False, False, [], False) == 0
    kinds = [cmd.split()[1] for cmd in remote.commands]
    assert kinds == ["exec-run", "import-bundle", "start"]
    assert len(follows) == 1 and len(setup.state.jobs) == 1
    assert setup.kinds == ["changes"]  # no second upload for the fallback
    # the runtime is remembered as old: the next attempt does not probe again
    remote.commands.clear()
    remote.run_replies = [(0, IMPORT_OK)]
    remote.json_replies = [{"ok": True}]
    assert c.cmd_exec(setup, "true", True, False, [], False) == 0
    assert [cmd.split()[1] for cmd in remote.commands] == ["import-bundle", "start"]


def test_a_dropped_connection_after_the_start_continues_with_follow(setup, monkeypatch):
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"part\n"))
    remote = use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out], error=KrError("The connection dropped")))
    continued = []

    def fake_follow(r, job_id, keep_following=True, reader=None):
        continued.append(reader.position)
        return "0"

    monkeypatch.setattr(c, "follow", fake_follow)
    assert c.cmd_exec(setup, "true", False, False, [], False) == 0
    assert continued == [5] and len(remote.commands) == 1


def test_a_lost_start_answer_checks_whether_the_job_exists(setup, monkeypatch, capsys):
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[IMPORT_OK + "\n"], error=KrError("dropped")))
    monkeypatch.setattr(c, "_job_states", lambda ctx_, remote, ids: {ids[0]: "absent"})
    with pytest.raises(KrError, match="dropped"):
        c.cmd_exec(setup, "true", True, False, [], False)
    assert setup.state.jobs == []  # confirmed absent: the record is removed again

    monkeypatch.setattr(c, "_job_states", lambda ctx_, remote, ids: {ids[0]: "started"})
    assert c.cmd_exec(setup, "true", True, False, [], False) == 0
    assert len(setup.state.jobs) == 1
    assert "is running" in capsys.readouterr().err


def test_a_start_error_line_is_reported_like_the_start_command(setup, monkeypatch):
    err = json.dumps({"ok": False, "reason": "bad", "error": "spec is wrong"})
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[IMPORT_OK + "\n" + err + "\n"]))
    monkeypatch.setattr(c, "_job_states", lambda ctx_, remote, ids: {ids[0]: "absent"})
    with pytest.raises(KrError, match="spec is wrong"):
        c.cmd_exec(setup, "true", False, False, [], False)
    assert setup.state.jobs == []


def test_a_damaged_block_is_handed_to_follow_which_asks_again_from_the_verified_offset(setup, monkeypatch):
    out = stream(IMPORT_OK + "\n", START_OK + "\n", block(0, b"ok\n"), "__KR_BLK__ 9 00000000 aGk=\n")
    use_remote(setup, monkeypatch, OneShellRemote(exec_output=[out]))
    seen = []
    monkeypatch.setattr(c, "follow", lambda r, job, keep_following=True, reader=None: seen.append(reader.position) or "0")
    assert c.cmd_exec(setup, "true", False, False, [], False) == 0
    assert seen == [3]


# ------------------------------------------------------------------ kr-remote exec-run


@linux_only
def test_exec_run_on_the_runtime_imports_starts_and_streams(kr_remote, monkeypatch, capsys):
    calls = []
    log = []
    monkeypatch.setattr(kr_remote, "import_bundle", lambda job, spec: calls.append(("import", job)) or {"ok": True})
    monkeypatch.setattr(kr_remote, "start_job", lambda job, spec: calls.append(("start", spec)))
    monkeypatch.setattr(kr_remote, "spawn_housekeeping", lambda: calls.append(("housekeeping",)))
    monkeypatch.setattr(kr_remote, "cmd_logs_framed", lambda job, follow, offset: log.append((job, follow, offset)) or 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo": {}, "bundle": {}, "job": {"mode": "exec"}})))
    assert kr_remote.cmd_exec_run("job-1") == 0
    assert calls == [("import", "job-1"), ("start", {"mode": "exec"}), ("housekeeping",)]
    assert log == [("job-1", True, 0)]
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line)["ok"] for line in lines] == [True, True]


@linux_only
def test_exec_run_stops_after_a_failed_import_and_does_not_start(kr_remote, monkeypatch, capsys):
    failure = {"ok": False, "reason": "missing-prerequisites", "detail": "d", "log": []}
    monkeypatch.setattr(kr_remote, "import_bundle", lambda job, spec: failure)
    monkeypatch.setattr(kr_remote, "start_job", lambda *a: pytest.fail("started"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo": {}, "bundle": {}, "job": {}})))
    assert kr_remote.cmd_exec_run("job-1") == 0
    assert json.loads(capsys.readouterr().out) == failure


@linux_only
def test_exec_run_without_follow_prints_no_log_and_a_known_job_is_refused(kr_remote, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(kr_remote, "import_bundle", lambda job, spec: {"ok": True})
    monkeypatch.setattr(kr_remote, "start_job", lambda *a: None)
    monkeypatch.setattr(kr_remote, "spawn_housekeeping", lambda: None)
    monkeypatch.setattr(kr_remote, "cmd_logs_framed", lambda *a: pytest.fail("streamed"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"repo": {}, "bundle": {}, "job": {}, "follow": False})))
    assert kr_remote.cmd_exec_run("job-1") == 0
    (tmp_path / "jobs" / "job-dup").mkdir()
    with pytest.raises(kr_remote.JobError, match="already exists"):
        kr_remote.cmd_exec_run("job-dup")


@linux_only
def test_exec_run_is_a_known_command(kr_remote, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["kr-remote", "exec-run", "job-1"])
    monkeypatch.setattr(kr_remote, "cmd_exec_run", lambda job: print("ran " + job) or 0)
    assert kr_remote.main() == 0
    assert "ran job-1" in capsys.readouterr().out
