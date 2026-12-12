"""Tests for kr attach's console handling, without a real terminal, Windows or AWS."""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import types

import pytest

from kiro_remote import console
from kiro_remote.config import KrError

# ------------------------------------------------------------------ raw_console


def test_raw_console_picks_the_class_for_the_os(monkeypatch):
    monkeypatch.setattr(console.os, "name", "posix")
    assert isinstance(console.raw_console(), console._PosixRawConsole)
    monkeypatch.setattr(console, "_WindowsRawConsole", lambda: "windows")
    monkeypatch.setattr(console.os, "name", "nt")
    assert console.raw_console() == "windows"


# ------------------------------------------------------------------ POSIX console


def test_posix_console_needs_a_terminal(monkeypatch):
    pytest.importorskip("termios")  # POSIX only; the console imports it on entry
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(isatty=lambda: True))
    with pytest.raises(KrError, match="interactive terminal"):
        console._PosixRawConsole().__enter__()


def test_posix_console_needs_stdout_to_be_a_terminal_too(monkeypatch):
    pytest.importorskip("termios")
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 7))
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(isatty=lambda: False))
    with pytest.raises(KrError, match="stdin and stdout"):
        console._PosixRawConsole().__enter__()


def test_posix_console_sets_raw_mode_and_restores_it(monkeypatch):
    termios = pytest.importorskip("termios")
    tty = pytest.importorskip("tty")
    events = []
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 7))
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: events.append(("get", fd)) or ["old"])
    monkeypatch.setattr(termios, "tcsetattr", lambda fd, when, attrs: events.append(("set", fd, when, attrs)))
    monkeypatch.setattr(tty, "setraw", lambda fd: events.append(("raw", fd)))
    with console._PosixRawConsole():
        assert events == [("get", 7), ("raw", 7)]
    assert events[-1] == ("set", 7, termios.TCSADRAIN, ["old"])


def test_posix_console_reads_from_the_descriptor(monkeypatch):
    seen = []
    monkeypatch.setattr(os, "read", lambda fd, size: seen.append((fd, size)) or b"ls\r")
    posix = console._PosixRawConsole()
    posix._fd = 5
    assert posix.read() == b"ls\r"
    assert seen == [(5, 4096)]


# ------------------------------------------------------------------ Windows console


class FakeKernel32:
    """Records calls. Modes are plain ints stored through the byref() stand-in."""

    def __init__(self, get_ok=(True, True), set_ok=(True, True)):
        self.get_ok, self.set_ok = list(get_ok), list(set_ok)
        self.calls = []
        self.reads = []

    def GetStdHandle(self, which):
        return which

    def GetConsoleMode(self, handle, ref):
        ref.value = 0x7 if handle == -10 else 0x1
        return self.get_ok.pop(0)

    def SetConsoleMode(self, handle, mode):
        self.calls.append(("mode", handle, mode))
        return self.set_ok.pop(0) if self.set_ok else True

    def GetConsoleCP(self):
        return 850

    def GetConsoleOutputCP(self):
        return 437

    def SetConsoleCP(self, cp):
        self.calls.append(("cp", cp))

    def SetConsoleOutputCP(self, cp):
        self.calls.append(("outcp", cp))

    def ReadConsoleW(self, handle, buf, size, count_ref, reserved):
        text = self.reads.pop(0) if self.reads else None
        if text is None:
            return 0
        buf.value = text
        count_ref.value = len(text)  # Box.__getitem__ slices the text
        return 1


class Box:
    def __init__(self):
        self.value = 0

    def __getitem__(self, item):
        return self.value[item] if isinstance(self.value, str) else None


def windows_console(kernel: FakeKernel32) -> console._WindowsRawConsole:
    win = object.__new__(console._WindowsRawConsole)
    win._ctypes = types.SimpleNamespace(byref=lambda box: box, create_unicode_buffer=lambda n: Box())
    win._wintypes = types.SimpleNamespace(DWORD=Box)
    win._k32 = kernel
    win._hin, win._hout = kernel.GetStdHandle(-10), kernel.GetStdHandle(-11)
    win._in_mode, win._out_mode = Box(), Box()
    win._high_surrogate = ""
    return win


def test_windows_console_enters_raw_vt_mode_and_restores():
    kernel = FakeKernel32()
    win = windows_console(kernel)
    assert win.__enter__() is win
    # input: processed, line and echo bits off, VT input on; output: VT processing on.
    assert kernel.calls[0] == ("mode", -10, 0x200)
    assert kernel.calls[1] == ("mode", -11, 0x1 | 0x4 | 0x8)
    assert kernel.calls[2:] == [("cp", 65001), ("outcp", 65001)]
    kernel.calls.clear()
    win.__exit__(None, None, None)
    assert kernel.calls == [("mode", -10, 0x7), ("mode", -11, 0x1), ("cp", 850), ("outcp", 437)]


@pytest.mark.parametrize("get_ok", [(False, True), (True, False)])
def test_windows_console_needs_a_real_console(get_ok):
    win = windows_console(FakeKernel32(get_ok=get_ok))
    with pytest.raises(KrError, match="real console window"):
        win.__enter__()


def test_windows_console_without_raw_input_support():
    win = windows_console(FakeKernel32(set_ok=(False,)))
    with pytest.raises(KrError, match="raw input mode"):
        win.__enter__()


def test_windows_console_without_vt_support_restores_input_mode():
    kernel = FakeKernel32(set_ok=(True, False))
    win = windows_console(kernel)
    with pytest.raises(KrError, match="virtual terminal mode"):
        win.__enter__()
    assert kernel.calls[-1] == ("mode", -10, 0x7)


def test_windows_console_read_returns_utf8_and_empty_on_failure():
    kernel = FakeKernel32()
    win = windows_console(kernel)
    kernel.reads = ["h\u00e9"]
    assert win.read() == "h\u00e9".encode()
    assert win.read() == b""


# ------------------------------------------------------------------ attach


class FakeShell:
    def __init__(self, frames):
        self.frames, self.sent, self.bytes, self.resizes = frames, [], [], []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def resize(self, cols, rows):
        self.resizes.append((cols, rows))

    async def send(self, text):
        self.sent.append(text)

    async def send_bytes(self, data):
        self.bytes.append(data)
        raise RuntimeError("socket closed")

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for frame in self.frames:
            await asyncio.sleep(0.05)  # let the input pump run
            yield frame


class FakeClient:
    def __init__(self, shell):
        self.shell, self.opened = shell, None

    def open_shell(self, **kwargs):
        self.opened = kwargs
        return self.shell


class FakeConsole:
    def __init__(self, keys=()):
        self.keys, self.entered, self.exited = list(keys), False, False
        self._idle = threading.Event()  # never set: read() blocks on it instead of spinning

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, *exc):
        self.exited = True

    def read(self):
        if self.keys:
            return self.keys.pop(0)
        # Block (not spin) when there is nothing to read, even if time.sleep is patched. After
        # __exit__ the reader thread is only a daemon waiting for the process to end, so wait longer.
        self._idle.wait(1.0 if self.exited else 0.01)
        return b""


def frame(channel, payload=b""):
    return types.SimpleNamespace(channel=channel, payload=payload)


def test_attach_streams_output_until_the_status_frame(monkeypatch, capsysbinary):
    from bedrock_agentcore.runtime.shell import ShellChannel

    shell = FakeShell([frame(ShellChannel.STDOUT, b"hello "), frame(ShellChannel.STDERR, b"err"),
                       frame(ShellChannel.STATUS), frame(ShellChannel.STDOUT, b"never")])
    client, fake = FakeClient(shell), FakeConsole()
    monkeypatch.setattr(console, "raw_console", lambda: fake)
    monkeypatch.setattr(console.shutil, "get_terminal_size", lambda: os.terminal_size((100, 30)))
    asyncio.run(console.attach(client, "arn:runtime", "sess-1", "tmux attach -t kr"))
    assert capsysbinary.readouterr().out == b"hello err\n"
    assert shell.sent == ["exec tmux attach -t kr\n"]
    assert shell.resizes == [(100, 30)]
    assert client.opened["runtime_arn"] == "arn:runtime" and client.opened["session_id"] == "sess-1"
    assert client.opened["shell_id"]
    assert fake.entered and fake.exited


def test_attach_stops_on_a_close_frame(monkeypatch, capsysbinary):
    from bedrock_agentcore.runtime.shell import ShellChannel

    shell = FakeShell([frame(ShellChannel.CLOSE), frame(ShellChannel.STDOUT, b"never")])
    monkeypatch.setattr(console, "raw_console", FakeConsole)
    asyncio.run(console.attach(FakeClient(shell), "arn", "s", "cmd"))
    assert capsysbinary.readouterr().out == b"\n"


def test_attach_reports_a_failed_input_task(monkeypatch, capsysbinary):
    from bedrock_agentcore.runtime.shell import ShellChannel

    shell = FakeShell([frame(ShellChannel.STDOUT, b"a"), frame(ShellChannel.STDOUT, b"b"),
                       frame(ShellChannel.STATUS)])
    monkeypatch.setattr(console, "raw_console", lambda: FakeConsole([b"x"]))
    with pytest.raises(KrError, match="terminal connection failed: socket closed"):
        asyncio.run(console.attach(FakeClient(shell), "arn", "s", "cmd"))
    assert shell.bytes == [b"x"]


def test_attach_sends_a_resize_when_the_terminal_changes(monkeypatch):
    from bedrock_agentcore.runtime.shell import ShellChannel

    current = {"size": os.terminal_size((80, 24))}
    monkeypatch.setattr(console.shutil, "get_terminal_size", lambda: current["size"])

    class ResizingShell(FakeShell):
        async def _iterate(self):
            await asyncio.sleep(0.02)
            current["size"] = os.terminal_size((120, 40))
            # Wait for the watcher to notice, however slow the machine is, instead of a fixed sleep.
            for _ in range(500):
                if len(self.resizes) >= 2:
                    break
                await asyncio.sleep(0.01)
            yield frame(ShellChannel.STATUS)

    shell = ResizingShell([])
    monkeypatch.setattr(console, "raw_console", FakeConsole)
    asyncio.run(console.attach(FakeClient(shell), "arn", "s", "cmd", resize_poll=0.01))
    assert shell.resizes == [(80, 24), (120, 40)]


def test_attach_times_out_when_the_shell_does_not_open(monkeypatch):
    class HangingShell(FakeShell):
        async def __aenter__(self):
            await asyncio.sleep(5)

    monkeypatch.setattr(console, "OPEN_TIMEOUT", 0.05)
    monkeypatch.setattr(console, "raw_console", FakeConsole)
    with pytest.raises(KrError, match=r"open a shell on the runtime within 0.05 seconds \(the open step"):
        asyncio.run(console.attach(FakeClient(HangingShell([])), "arn", "s", "cmd"))


def test_windows_console_keeps_a_split_surrogate_pair_together():
    kernel = FakeKernel32()
    win = windows_console(kernel)
    kernel.reads = ["a\ud83d", "\ude00b"]  # U+1F600 split across two reads
    assert win.read() == b"a"
    assert win.read() == "\U0001F600b".encode()


def test_windows_console_reads_again_when_only_a_high_surrogate_arrived():
    kernel = FakeKernel32()
    win = windows_console(kernel)
    kernel.reads = ["\ud83d", "\ude00"]
    assert win.read() == "\U0001F600".encode()


def test_attach_fails_promptly_when_input_fails_and_no_output_arrives(monkeypatch):
    class SilentShell(FakeShell):
        async def _iterate(self):
            await asyncio.sleep(30)  # the remote end says nothing, so only the pump can end this
            yield frame(0)

    fake = FakeConsole([b"x"])
    monkeypatch.setattr(console, "raw_console", lambda: fake)

    async def run():
        with pytest.raises(KrError, match="terminal connection failed: socket closed"):
            await asyncio.wait_for(console.attach(FakeClient(SilentShell([])), "arn", "s", "cmd"), 5)

    asyncio.run(run())
    assert fake.exited  # the terminal was restored


def test_attach_fails_promptly_when_the_resize_fails(monkeypatch):
    class SilentShell(FakeShell):
        async def resize(self, cols, rows):
            self.resizes.append((cols, rows))
            if len(self.resizes) > 1:
                raise RuntimeError("resize refused")

        async def _iterate(self):
            await asyncio.sleep(30)
            yield frame(0)

    sizes = iter([os.terminal_size((80, 24))] + [os.terminal_size((90, 30))] * 1000)
    monkeypatch.setattr(console.shutil, "get_terminal_size", lambda: next(sizes))
    monkeypatch.setattr(console, "raw_console", FakeConsole)

    async def run():
        with pytest.raises(KrError, match="resize refused"):
            await asyncio.wait_for(console.attach(FakeClient(SilentShell([])), "arn", "s", "cmd",
                                                  resize_poll=0.01), 5)

    asyncio.run(run())
