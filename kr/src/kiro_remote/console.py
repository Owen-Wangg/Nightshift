"""Attach the local terminal to a remote tmux session (kr attach), on Windows, macOS and Linux."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import threading
import time
import uuid

from .config import KrError


class _WindowsRawConsole:
    """Puts the Windows console into raw VT mode for a remote terminal session."""

    STD_INPUT_HANDLE, STD_OUTPUT_HANDLE = -10, -11
    ENABLE_PROCESSED_INPUT, ENABLE_LINE_INPUT, ENABLE_ECHO_INPUT = 0x1, 0x2, 0x4
    ENABLE_VIRTUAL_TERMINAL_INPUT = 0x200
    ENABLE_VIRTUAL_TERMINAL_PROCESSING, DISABLE_NEWLINE_AUTO_RETURN = 0x4, 0x8

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._ctypes, self._wintypes = ctypes, wintypes
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._hin = self._k32.GetStdHandle(self.STD_INPUT_HANDLE)
        self._hout = self._k32.GetStdHandle(self.STD_OUTPUT_HANDLE)
        self._in_mode, self._out_mode = wintypes.DWORD(), wintypes.DWORD()
        self._high_surrogate = ""  # a high surrogate at the end of one read waits for its pair

    def __enter__(self):
        k32, ct = self._k32, self._ctypes
        if not (k32.GetConsoleMode(self._hin, ct.byref(self._in_mode))
                and k32.GetConsoleMode(self._hout, ct.byref(self._out_mode))):
            raise KrError("kr attach needs a real console window (Windows Terminal or PowerShell).")
        self._in_cp, self._out_cp = k32.GetConsoleCP(), k32.GetConsoleOutputCP()
        raw_in = (self._in_mode.value & ~(self.ENABLE_PROCESSED_INPUT | self.ENABLE_LINE_INPUT
                                          | self.ENABLE_ECHO_INPUT)) | self.ENABLE_VIRTUAL_TERMINAL_INPUT
        vt_out = self._out_mode.value | self.ENABLE_VIRTUAL_TERMINAL_PROCESSING | self.DISABLE_NEWLINE_AUTO_RETURN
        if not k32.SetConsoleMode(self._hin, raw_in):
            raise KrError("This console doesn't support raw input mode. Use Windows Terminal.")
        if not k32.SetConsoleMode(self._hout, vt_out):
            k32.SetConsoleMode(self._hin, self._in_mode.value)  # don't leave the input half-changed
            raise KrError("This console doesn't support virtual terminal mode. Use Windows Terminal.")
        k32.SetConsoleCP(65001)
        k32.SetConsoleOutputCP(65001)
        return self

    def __exit__(self, *exc):
        k32 = self._k32
        k32.SetConsoleMode(self._hin, self._in_mode.value)
        k32.SetConsoleMode(self._hout, self._out_mode.value)
        k32.SetConsoleCP(self._in_cp)
        k32.SetConsoleOutputCP(self._out_cp)

    def read(self) -> bytes:
        """Blocking read of keystrokes (as VT sequences), returned as UTF-8."""
        buf = self._ctypes.create_unicode_buffer(1024)
        count = self._wintypes.DWORD()
        while True:
            if not self._k32.ReadConsoleW(self._hin, buf, 1024, self._ctypes.byref(count), None):
                return b""
            text = self._high_surrogate + buf[: count.value]
            self._high_surrogate = ""
            # A surrogate pair (an emoji) can be split across two reads; keep the first half.
            if text and "\ud800" <= text[-1] <= "\udbff":
                self._high_surrogate, text = text[-1], text[:-1]
            if text:
                return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


class _PosixRawConsole:
    def __enter__(self):
        import termios
        import tty

        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise KrError("kr attach needs an interactive terminal (stdin and stdout must both be a terminal).")
        self._fd = sys.stdin.fileno()
        self._old = termios.tcgetattr(self._fd)
        tty.setraw(self._fd)
        return self

    def __exit__(self, *exc):
        import termios

        termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)

    def read(self) -> bytes:
        return os.read(self._fd, 4096)


def raw_console():
    return _WindowsRawConsole() if os.name == "nt" else _PosixRawConsole()


# How long opening the shell may take; the cold-start wait happens earlier, in Remote.wake().
OPEN_TIMEOUT = 90


async def attach(client, runtime_arn: str, session_id: str, command: str,
                 resize_poll: float = 1.0) -> None:
    from bedrock_agentcore.runtime.shell import ShellChannel

    loop = asyncio.get_running_loop()
    failures: list = []
    shell_cm = client.open_shell(runtime_arn=runtime_arn, session_id=session_id, shell_id=str(uuid.uuid4()))
    started = time.monotonic()
    try:
        shell = await asyncio.wait_for(shell_cm.__aenter__(), OPEN_TIMEOUT)
    except asyncio.TimeoutError:
        raise KrError(f"Couldn't open a shell on the runtime within {OPEN_TIMEOUT:g} seconds (the open step "
                      f"waited {time.monotonic() - started:.1f} s). Try again.") from None
    try:
        with raw_console() as console:
            size = shutil.get_terminal_size()
            await shell.resize(size.columns, size.lines)
            await shell.send(f"exec {command}\n")

            # The console read blocks until the next key. Read in a daemon thread, not
            # the default executor: asyncio.run() waits for executor threads on exit,
            # so a blocked read would keep the client open after tmux detaches.
            keys: asyncio.Queue = asyncio.Queue()

            def read_keys():
                while True:
                    data = console.read()
                    if not data:
                        time.sleep(0.05)  # console closed or read failed; don't spin
                        continue
                    try:
                        loop.call_soon_threadsafe(keys.put_nowait, data)
                    except RuntimeError:  # event loop already closed
                        return

            threading.Thread(target=read_keys, daemon=True).start()

            async def pump_input():
                while True:
                    await shell.send_bytes(await keys.get())

            async def watch_resize():
                nonlocal size
                while True:
                    await asyncio.sleep(resize_poll)
                    new = shutil.get_terminal_size()
                    if new != size:
                        size = new
                        await shell.resize(size.columns, size.lines)

            async def relay_output():
                out = sys.stdout.buffer
                async for frame in shell:
                    if frame.channel in (ShellChannel.STDOUT, ShellChannel.STDERR):
                        out.write(frame.payload)
                        out.flush()
                    elif frame.channel in (ShellChannel.STATUS, ShellChannel.CLOSE):
                        return

            tasks = [asyncio.create_task(pump_input()), asyncio.create_task(watch_resize())]
            relay = asyncio.create_task(relay_output())
            try:
                # The pumps never finish on their own, so one that is done has failed: stop at once
                # instead of waiting for output that can no longer be answered.
                await asyncio.wait([relay, *tasks], return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (relay, *tasks):
                    task.cancel()
                await asyncio.gather(relay, *tasks, return_exceptions=True)
            failures = [t.exception() for t in tasks if t.done() and not t.cancelled() and t.exception()]
            if not failures and relay.done() and not relay.cancelled() and relay.exception():
                raise relay.exception()
    finally:
        await shell_cm.__aexit__(*sys.exc_info())
    print()
    if failures:
        raise KrError(f"The terminal connection failed: {failures[0]}")
