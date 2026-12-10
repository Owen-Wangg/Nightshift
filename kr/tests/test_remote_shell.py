"""The runtime shell protocol: the real script run by a local bash, and _run_script with a fake shell."""

from __future__ import annotations

import asyncio
import codecs
import os
import shutil
import sys
import threading
import time
import types

import pytest

from kiro_remote import remote as r
from kiro_remote.config import KrError

posix_bash = pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bash") is None,
                                reason="needs a POSIX pty and bash")


# ------------------------------------------------------------------ the real script in a pty


def run_in_pty(script: str, flt: r.OutputFilter, deadline: float = 60.0) -> bytes:
    """Type script into an interactive bash on a pty, like the runtime shell, until flt is done."""
    import pty
    import select
    import subprocess

    master, slave = pty.openpty()
    env = {"PATH": os.environ["PATH"], "HOME": "/tmp", "TERM": "dumb"}  # nosec B108
    proc = subprocess.Popen(["bash", "--norc", "--noprofile", "-i"], stdin=slave, stdout=slave,
                            stderr=slave, env=env, close_fds=True, start_new_session=True)
    os.close(slave)
    os.set_blocking(master, False)
    pending = [piece.encode() for piece in r.split_script(script)]
    chunk = b""
    raw = b""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    end = time.monotonic() + deadline
    try:
        while time.monotonic() < end:
            want_write = bool(chunk or pending)
            readable, writable, _ = select.select([master], [master] if want_write else [], [], 0.2)
            if readable:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    break
                if not data:
                    break
                raw += data
                if flt.feed(decoder.decode(data)):
                    break
            if writable:
                if not chunk:
                    chunk = pending.pop(0)
                try:
                    chunk = chunk[os.write(master, chunk):]
                except BlockingIOError:
                    pass
        else:
            pytest.fail(f"timed out; output so far: {flt.text[-300:]!r} raw tail: {raw[-300:]!r}")
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
    return raw


def run_script_locally(command: str, stdin: bytes | None = None, tty_stdin: bool = False):
    flt = r.OutputFilter(None)
    run_in_pty(r.build_script(command, flt.token, stdin, tty_stdin), flt)
    return flt


@posix_bash
def test_script_returns_output_and_exit_status():
    flt = run_script_locally("echo hello; echo oops >&2; exit 3")
    assert flt.rc == 3
    assert sorted(flt.text.split()) == ["hello", "oops"]


@posix_bash
def test_script_runs_multiline_commands_with_comments_and_quotes():
    flt = run_script_locally("echo 'a b' # trailing comment\nif true; then\n  echo \"two\"\nfi\n")
    assert flt.rc == 0
    assert flt.text.split("\n")[:2] == ["a b", "two"]


@posix_bash
def test_script_passes_stdin_to_the_command():
    flt = run_script_locally("tr a-z A-Z", stdin=b"hello stdin\n")
    assert (flt.rc, flt.text.strip()) == (0, "HELLO STDIN")


@posix_bash
def test_script_streams_large_stdin_intact():
    import hashlib

    data = os.urandom(300 * 1024)  # 400 KB of base64 through a terminal
    flt = run_script_locally("sha256sum | cut -c1-64", stdin=data)
    assert flt.rc == 0
    assert flt.text.strip() == hashlib.sha256(data).hexdigest()
    flt = run_script_locally("wc -c", stdin=data)
    assert flt.text.strip() == str(len(data))


@posix_bash
def test_script_gives_a_stdin_reader_end_of_file_without_stdin():
    # Without < /dev/null, cat would wait on the terminal until the deadline.
    flt = run_script_locally("cat; echo done")
    assert (flt.rc, flt.text.strip()) == (0, "done")


@posix_bash
def test_script_leaves_stdin_on_the_terminal_for_kr_sh():
    assert "< /dev/null" not in r.build_script("cat", "tok", None, True)
    assert "< /dev/null" in r.build_script("cat", "tok", None, False)


@posix_bash
def test_script_output_cannot_imitate_the_markers():
    flt = run_script_locally("echo __KR_RC_other_0; echo end")
    assert flt.rc == 0 and "__KR_RC_other_0" in flt.text


@posix_bash
def test_script_cleans_up_its_files():
    flt = r.OutputFilter(None)
    script = r.build_script("echo x", flt.token)
    name = next(line for line in script.splitlines() if line.startswith("cat > ")).split()[2].split(".")[0]
    run_in_pty(script, flt)
    assert not [p for p in (name + ".sh", name + ".cmd.b64", name + ".in") if os.path.exists(p)]


# ------------------------------------------------------------------ _run_script with a fake shell


def frame(channel, payload=b""):
    return types.SimpleNamespace(channel=channel, payload=payload)


class ScriptedShell:
    """Answers like the runtime shell: echoes the probe, then runs the script on seeing the last line."""

    def __init__(self, token, *, answer_probe=True, run_script=True, probe_delay=0.0, send_delay=0.0):
        self.token, self.sent = token, []
        self.answer_probe, self.run_script, self.probe_delay, self.send_delay = (
            answer_probe, run_script, probe_delay, send_delay)
        self.out: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def send(self, text):
        self.sent.append(text)
        if self.send_delay:
            await asyncio.sleep(self.send_delay)
        from bedrock_agentcore.runtime.shell import ShellChannel

        if text.startswith("echo __KR_READ"):
            if self.answer_probe:
                reply = [frame(ShellChannel.STDOUT, b"$ " + text.encode() + b"\r\n"),
                         frame(ShellChannel.STDOUT, f"{r.ready_marker(self.token)}\r\n$ ".encode())]
                asyncio.get_running_loop().call_later(self.probe_delay, lambda: [self.out.put_nowait(f) for f in reply])
        elif text.endswith("exit\n") and self.run_script:
            self.out.put_nowait(frame(ShellChannel.STDOUT, f"{r.begin_marker(self.token)}\r\nhi\r\n".encode()))
            self.out.put_nowait(frame(ShellChannel.STDOUT, f"\r\n{r.rc_marker(self.token)}0\r\n".encode()))

    def __aiter__(self):
        return self._frames()

    async def _frames(self):
        while True:
            item = await self.out.get()
            if item is None:
                return
            yield item


class FakeClient:
    def __init__(self, shell):
        self.shell, self.opened = shell, None

    def open_shell(self, **kwargs):
        self.opened = kwargs
        return self.shell


def make_remote(shell):
    remote = r.Remote.__new__(r.Remote)
    remote._woken, remote._shells = True, 0
    remote._client = lambda: FakeClient(shell)
    remote.runtime_arn, remote.session_id = "arn", "sess"
    return remote


def run_fake(shell, flt, remote=None):
    script = r.build_script("echo hi", flt.token, b"x" * 20000)
    remote = remote or make_remote(shell)
    asyncio.run(remote._run_script(script, flt))
    return script


def test_ready_probe_comes_first_and_the_script_goes_in_small_pieces():
    flt = r.OutputFilter(None, "tok")
    shell = ScriptedShell("tok")
    script = run_fake(shell, flt)
    assert shell.sent[0] == r._ready_cmd("tok") + "\n"
    assert "".join(shell.sent[1:]) == script
    assert len(shell.sent) > 5 and all(len(p.encode()) <= 4096 for p in shell.sent[1:])
    assert (flt.rc, flt.text) == (0, "hi\n") and shell.closed


def test_the_ready_probe_is_not_matched_by_its_own_echo():
    assert r.ready_marker("tok") not in r._ready_cmd("tok")


def test_open_passes_a_reconnect_configuration():
    from bedrock_agentcore.runtime.shell import ReconnectConfig

    shell, flt = ScriptedShell("tok"), r.OutputFilter(None, "tok")
    remote = make_remote(shell)
    client = FakeClient(shell)
    remote._client = lambda: client
    run_fake(shell, flt, remote)
    config = client.opened["reconnect_config"]
    assert isinstance(config, ReconnectConfig) and config.on_reconnect is not None


def test_a_silent_shell_times_out_in_the_ready_phase_and_names_it(monkeypatch):
    monkeypatch.setattr(r, "READY_TIMEOUT_FIRST", 0.05)
    shell = ScriptedShell("tok", answer_probe=False)
    with pytest.raises(KrError, match=r"get a reply from the shell on the runtime within 0.05 seconds "
                                      r"\(the ready step waited 0\.\d s\)") as info:
        run_fake(shell, r.OutputFilter(None, "tok"))
    assert "internet" not in str(info.value)
    assert len(shell.sent) == 1  # nothing big was sent to a shell that never answered
    assert shell.closed


def test_only_the_first_shell_of_a_session_gets_the_longer_ready_timeout(monkeypatch):
    monkeypatch.setattr(r, "READY_TIMEOUT_FIRST", 5)
    monkeypatch.setattr(r, "READY_TIMEOUT", 0.05)
    remote = make_remote(None)
    shells = [ScriptedShell("tok", probe_delay=0.2), ScriptedShell("tok", probe_delay=0.2)]
    remote._client = lambda: FakeClient(shells.pop(0))
    script = r.build_script("echo hi", "tok")
    asyncio.run(remote._run_script(script, r.OutputFilter(None, "tok")))  # slow but within 5 s
    with pytest.raises(KrError, match="ready step"):
        asyncio.run(remote._run_script(script, r.OutputFilter(None, "tok")))


def test_a_stuck_send_times_out_in_the_send_phase(monkeypatch):
    monkeypatch.setattr(r, "SEND_TIMEOUT", 0.05)
    shell = ScriptedShell("tok", send_delay=1)
    with pytest.raises(KrError, match=r"send the ready check to the runtime within 0.05 seconds \(the send step"):
        run_fake(shell, r.OutputFilter(None, "tok"))


def test_a_command_that_never_starts_times_out_in_the_begin_phase(monkeypatch):
    monkeypatch.setattr(r, "BEGIN_TIMEOUT", 0.05)
    shell = ScriptedShell("tok", run_script=False)
    with pytest.raises(KrError, match=r"start the command on the runtime within 0.05 seconds \(the begin step"):
        run_fake(shell, r.OutputFilter(None, "tok"))
    assert shell.closed


def test_opening_the_shell_times_out_in_the_open_phase(monkeypatch):
    class Hanging(ScriptedShell):
        async def __aenter__(self):
            await asyncio.sleep(5)

    monkeypatch.setattr(r, "SHELL_TIMEOUT", 0.05)
    with pytest.raises(KrError, match=r"open a shell on the runtime within 0.05 seconds \(the open step"):
        run_fake(Hanging("tok"), r.OutputFilter(None, "tok"))


def test_output_is_read_while_the_script_is_still_being_sent():
    # The shell prints a lot while it receives the script; if nobody reads, a real socket stalls.
    from bedrock_agentcore.runtime.shell import ShellChannel

    class Chatty(ScriptedShell):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.backlog: list = []

        async def send(self, text):
            self.backlog.append(self.out.qsize())  # unread frames when the next piece goes out
            await super().send(text)
            for _ in range(3):
                self.out.put_nowait(frame(ShellChannel.STDOUT, b"> \r\n"))
            await asyncio.sleep(0.01)

    shell = Chatty("tok")
    flt = r.OutputFilter(None, "tok")
    run_fake(shell, flt)
    assert flt.rc == 0 and len(shell.backlog) > 5 and max(shell.backlog) <= 3


def test_a_closed_connection_without_an_exit_status_leaves_rc_unset():
    from bedrock_agentcore.runtime.shell import ShellChannel

    shell = ScriptedShell("tok", run_script=False)
    shell.out.put_nowait(frame(ShellChannel.CLOSE))
    flt = r.OutputFilter(None, "tok")
    run_fake(shell, flt)
    assert flt.rc is None


# ------------------------------------------------------------------ replay after a reconnect


def test_replayed_output_is_not_fed_twice():
    guard = r.ReplayGuard()
    seen = [guard.feed("hello "), guard.feed("world\n")]
    guard.reconnected()
    seen += [guard.feed("hello wor"), guard.feed("ld\nmore\n")]
    assert "".join(seen) == "hello world\nmore\n"


def test_output_after_a_reconnect_without_replay_passes_through():
    guard = r.ReplayGuard()
    guard.feed("first line\n")
    guard.reconnected()
    assert guard.feed("something else entirely\n") == "something else entirely\n"


def test_a_replay_that_starts_part_way_through_what_we_saw_is_trimmed():
    guard = r.ReplayGuard()
    guard.feed("0123456789" * 10 + "tail\n")
    guard.reconnected()
    assert guard.feed("56789" * 4 + "tail\nnew\n").endswith("new\n")


def test_replay_does_not_repeat_output_through_the_filter():
    guard, seen = r.ReplayGuard(), []
    flt = r.OutputFilter(seen.append, "tok")
    stream = f"noise\r\n{r.begin_marker('tok')}\r\nline one\r\nline two\r\n"
    assert not flt.feed(guard.feed(stream))
    guard.reconnected()
    tail = f"\r\n{r.rc_marker('tok')}7\r\n"
    assert flt.feed(guard.feed(stream + tail))
    assert "".join(seen) == "line one\nline two\n" and flt.rc == 7


def test_run_json_ignores_noise_around_the_json(monkeypatch):
    from kiro_remote import remote as r

    remote = r.Remote(None, "arn:x", "sess")
    for out in ('{"ok": true}\nwarning: x', '[warn] odd\n{"ok": true}', '  {"ok": true}  '):
        monkeypatch.setattr(remote, "run", lambda *a, _o=out, **k: (0, _o))
        assert remote.run_json("x") == {"ok": True}


def test_run_json_raises_when_ok_is_false_without_an_error(monkeypatch):
    from kiro_remote import remote as r
    from kiro_remote.config import KrError

    remote = r.Remote(None, "arn:x", "sess")
    monkeypatch.setattr(remote, "run", lambda *a, **k: (3, '{"ok": false}'))
    with pytest.raises(KrError, match="exit 3"):
        remote.run_json("x")


def test_waking_retries_throttling(monkeypatch):
    import types

    from botocore.exceptions import ClientError

    from kiro_remote import remote as r

    outcomes = [ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "InvokeAgentRuntime"),
                {"response": types.SimpleNamespace(read=lambda: b"{}")}]

    class FakeClient:
        def invoke_agent_runtime(self, **kwargs):
            out = outcomes.pop(0)
            if isinstance(out, Exception):
                raise out
            return out

    monkeypatch.setattr(r.time, "sleep", lambda s: None)
    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    remote.wake()
    assert remote._woken and not outcomes


def test_stop_makes_the_next_command_wake_again():
    import types

    from kiro_remote import remote as r

    class Gone(Exception):
        pass

    class FakeClient:
        exceptions = types.SimpleNamespace(ResourceNotFoundException=Gone)

        def stop_runtime_session(self, **kwargs):
            pass

    remote = r.Remote(types.SimpleNamespace(client=lambda *a, **k: FakeClient()), "arn:x", "sess")
    remote._woken = True
    assert remote.stop() is True
    assert remote._woken is False


def _failing_remote(error):
    remote = make_remote(None)

    async def boom(script, flt):
        raise error

    remote._run_script = boom
    return remote


def test_run_turns_transient_failures_into_krerror_so_follow_can_reconnect(monkeypatch):
    from botocore.exceptions import ClientError, EndpointConnectionError

    pauses = []
    main = threading.current_thread()

    def fake_sleep(seconds):
        # r.time is the global time module: background threads left by other tests also call
        # time.sleep while this test runs, so record only this thread's back-off pauses.
        if threading.current_thread() is main:
            pauses.append(seconds)

    monkeypatch.setattr(r.time, "sleep", fake_sleep)  # the retry back-off is 1-2 s each; don't wait for it

    for error in (ConnectionResetError("reset"),
                  ClientError({"Error": {"Code": "ThrottlingException"}}, "InvokeAgentRuntime")):
        with pytest.raises(KrError, match="connection to the runtime failed"):
            _failing_remote(error).run("echo hi")
    with pytest.raises(KrError, match="offline"):  # no connection at all: the plain hint, not the endpoint URL
        _failing_remote(EndpointConnectionError(endpoint_url="https://x")).run("echo hi")
    assert pauses and all(1.0 <= pause < 2.0 for pause in pauses)


def test_run_leaves_login_and_other_errors_alone():
    from botocore.exceptions import ClientError, NoCredentialsError

    for error in (NoCredentialsError(), ValueError("bug"),
                  ClientError({"Error": {"Code": "AccessDeniedException"}}, "InvokeAgentRuntime")):
        with pytest.raises(type(error)):
            _failing_remote(error).run("echo hi")
