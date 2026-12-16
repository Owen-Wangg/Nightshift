"""Talking to a developer's AgentCore runtime: sessions and the runtime shell."""

from __future__ import annotations

import asyncio
import base64
import codecs
import concurrent.futures
import contextlib
import json
import random
import re
import threading
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from .aws import NETWORK_HINT, load_sdk
from .config import KrError

if TYPE_CHECKING:
    import boto3


# The shell is a terminal: everything before the begin marker (prompt, command echo,
# heredoc continuation prompts) is dropped, and the exit-status marker ends the output.
# Both markers carry a random per-run token so command output can't imitate them, and
# each is split with "" in the command we send so the echo of the command never matches.
def new_token() -> str:
    return uuid.uuid4().hex[:16]


def begin_marker(token: str) -> str:
    return f"__KR_BEGIN_{token}__"


def rc_marker(token: str) -> str:
    return f"__KR_RC_{token}_"


def _begin_cmd(token: str) -> str:
    return f'echo __KR_BEG""IN_{token}__'


def _rc_cmd(token: str) -> str:
    # Save the command's status before the extra echo overwrites $?.
    return f'KR_S=$?; echo; echo "__KR_R""C_{token}_$KR_S"'


# Linux terminals accept at most 4095 bytes per input line, so payloads go in short lines.
_CHUNK = 1000
# A big frame sent to a shell that is still starting can stall it, so the script goes in small pieces.
SEND_LIMIT = 4096
MAX_STDIN = 512 * 1024


def split_script(script: str, limit: int = SEND_LIMIT) -> list[str]:
    """Cut a script into pieces of at most limit bytes, at line boundaries."""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for line in re.findall(r"[^\n]*\n|[^\n]+", script):  # split on \n only: bash does not break on U+2028, \x0b, \x0c, \x85
        length = len(line.encode("utf-8"))
        if length > limit:
            raise KrError("A line in the command is too long to send to the runtime.")
        if size + length > limit and current:
            pieces.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += length
    if current:
        pieces.append("".join(current))
    return pieces
# Each phase of a run has its own timeout, and a timeout message names the phase.
# open: the WebSocket handshake. ready: the shell answers a tiny probe (longer for the first shell
# of a session, which can still be starting). send: one piece of the script is accepted.
# begin: bash starts the command after the whole script was sent.
SHELL_TIMEOUT = 90  # default for _within, and the open phase
READY_TIMEOUT = 30
READY_TIMEOUT_FIRST = 120
SEND_TIMEOUT = 30
BEGIN_TIMEOUT = 90
# A session that was used a moment ago is up: open the shell without waking it first, with a short open timeout.
# If that open fails (timeout, conflict, connection error), wake the session and open again as before.
FAST_OPEN_TIMEOUT = 10
# How long the SDK keeps trying to reattach after the connection drops (close code 1001 and others).
RECONNECT_WINDOW = 300
# AgentCore answers "Session operation in progress, please retry" when several kr commands wake the
# same cold session at once (for example three kr exec --bg in a row). They all get through if they retry.
WAKE_RETRY_SECONDS = 150
# When AWS cannot even be reached (no connection, DNS failure), give up after this long instead of retrying
# for WAKE_RETRY_SECONDS: a laptop that is offline will not come back while we wait.
WAKE_OFFLINE_SECONDS = 20
# A WebSocket that fails before any of the command was sent is opened again this many times in total.
RUN_CONNECT_ATTEMPTS = 3
# A boto3 Session is not thread safe: creating clients from one session in several threads at once
# (kr stop --all) can fail at random. Client creation goes through this lock; the clients themselves are safe.
_CLIENT_LOCK = threading.Lock()


# The shell SDK is imported in _run_script, in the calling thread. Do not import it (or boto3) on a background
# thread: two threads importing boto3 at once can see a half-initialized module ("no attribute Session").


async def _within(awaitable, what: str, timeout: float | None = None, phase: str = "open"):
    timeout = SHELL_TIMEOUT if timeout is None else timeout
    started = time.monotonic()
    try:
        return await asyncio.wait_for(awaitable, timeout)
    except asyncio.TimeoutError:
        raise KrError(_timeout_message(what, timeout, phase, time.monotonic() - started)) from None


def _timeout_message(what: str, timeout: float, phase: str, elapsed: float) -> str:
    return (f"Couldn't {what} within {timeout:g} seconds (the {phase} step waited {elapsed:.1f} s). "
            "The runtime did not answer in time. Try again. Jobs that already started keep running; "
            "check them with `ns status`.")


def ready_marker(token: str) -> str:
    return f"__KR_READY_{token}__"


def _ready_cmd(token: str) -> str:
    return f'echo __KR_READ""Y_{token}__'


class ReplayGuard:
    """Drops output the server replays after a reconnect that we already received.

    The server keeps up to 256 KB of output for a detached shell and replays it when the
    client reattaches. Feeding that twice to OutputFilter would repeat output and could match
    a marker again. We remember what we saw; after a reconnect the first new text is compared
    with it, and the part that repeats is dropped. Text that does not overlap is passed on.
    """

    LIMIT = 512 * 1024
    PROBE = 64

    def __init__(self):
        self.raw = ""
        self._held: str | None = None  # text since the reconnect, until the overlap is decided
        self.epoch = 0  # counts reconnects, so the reader can restart its byte decoder once per reconnect

    def reconnected(self) -> None:
        self._held = ""
        self.epoch += 1

    def feed(self, text: str) -> str:
        if self._held is None:
            return self._take(text)
        new = self._held + text
        if not new:
            return ""
        size = len(self.raw)
        probe = new[:min(self.PROBE, size)]
        start = 0
        while True:
            pos = self.raw.find(probe, start)
            if pos < 0:
                self._held = None  # no overlap: this is new output
                return self._take(new)
            overlap = min(len(new), size - pos)
            if self.raw[pos:pos + overlap] == new[:overlap]:
                break
            start = pos + 1
        if len(new) < size - pos:
            self._held = new  # still inside the replay; wait for more
            return ""
        self._held = None
        return self._take(new[size - pos:])

    def _take(self, text: str) -> str:
        self.raw = (self.raw + text)[-self.LIMIT:]
        return text


async def _wait_for_event(event: asyncio.Event, reader: asyncio.Task, timeout: float, what: str,
                          phase: str) -> bool:
    """Wait for event. False if the output ended first; raises KrError on timeout."""
    started = time.monotonic()
    waiter = asyncio.ensure_future(event.wait())
    try:
        await asyncio.wait({waiter, reader}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiter.cancel()
    if event.is_set():
        return True
    if reader.done():
        reader.result()  # re-raise a read failure; otherwise the stream just ended
        return False
    raise KrError(_timeout_message(what, timeout, phase, time.monotonic() - started))


def new_session_id(developer: str) -> str:
    # AgentCore session IDs must be at least 33 characters.
    return f"kr-{developer}-{uuid.uuid4().hex}"


def heredoc(path: str, data: bytes) -> str:
    """Shell lines that write data (base64-encoded, short lines) to path."""
    encoded = base64.b64encode(data).decode()
    lines = [encoded[i:i + _CHUNK] for i in range(0, len(encoded), _CHUNK)] or [""]
    return f"cat > {path} <<'KR_EOF'\n" + "\n".join(lines) + "\nKR_EOF\n"


class OutputFilter:
    """Drops shell noise before the begin marker and stops at the exit-status marker."""

    STREAM_CAPTURE_LIMIT = 256 * 1024  # characters kept in .text while on_text is streaming the output

    def __init__(self, on_text: Callable[[str], None] | None, token: str | None = None):
        self.on_text = on_text
        self.token = token or new_token()
        self.begin = begin_marker(self.token)
        self.rc_prefix = rc_marker(self.token)
        self._rc_pattern = re.compile(r"\n?" + re.escape(self.rc_prefix) + r"(\d+)\n")
        self.started = False
        self.held_cr = ""
        self.pending = ""
        self.captured: list[str] = []
        self._captured_size = 0
        self.rc: int | None = None

    def feed(self, text: str) -> bool:
        """Process a chunk of output. Returns True once the command has finished."""
        # The terminal turns "\n" into "\r\n"; undo that and keep bare "\r" (progress bars).
        # A "\r" at the end of a chunk waits for the next chunk, which may start with "\n".
        text = self.held_cr + text
        self.held_cr = "\r" if text.endswith("\r") else ""
        if self.held_cr:
            text = text[:-1]
        self.pending += text.replace("\r\n", "\n")
        if not self.started:
            idx = self.pending.find(self.begin)
            if idx < 0:
                self.pending = self.pending[-(len(self.begin) + 8):]
                return False
            self.started = True
            rest = self.pending[idx + len(self.begin):]
            self.pending = rest.removeprefix("\n")
        match = self._rc_pattern.search(self.pending)
        if match:
            self._emit(self.pending[:match.start()])
            self.rc = int(match.group(1))
            self.pending = ""
            return True
        # Hold back only a tail that could still become the RC marker.
        safe = len(self.pending) - self._held_tail_len()
        if safe > 0:
            self._emit(self.pending[:safe])
            self.pending = self.pending[safe:]
        return False

    def _held_tail_len(self) -> int:
        """Length of the pending suffix that may still turn into the RC marker."""
        pending = self.pending
        prefix = self.rc_prefix
        # A full prefix followed only by digits: the marker waits for its newline.
        idx = pending.rfind(prefix)
        if idx >= 0:
            after = pending[idx + len(prefix):]
            if after == "" or after.isdigit():
                if idx > 0 and pending[idx - 1] == "\n":
                    idx -= 1
                return len(pending) - idx
        # Otherwise the longest suffix that is a proper prefix of "\n" + prefix.
        full = "\n" + prefix
        for n in range(min(len(pending), len(full) - 1), 0, -1):
            if full.startswith(pending[-n:]) or prefix.startswith(pending[-n:]):
                return n
        return 0

    def _emit(self, text: str) -> None:
        if not text:
            return
        self.captured.append(text)
        self._captured_size += len(text)
        if self.on_text:
            self.on_text(text)
            # Streaming callers (kr logs --follow) never read the text: keep only a tail.
            while self._captured_size > self.STREAM_CAPTURE_LIMIT and len(self.captured) > 1:
                self._captured_size -= len(self.captured.pop(0))

    @property
    def text(self) -> str:
        return "".join(self.captured)


def build_script(command: str, token: str, stdin: bytes | None = None, tty_stdin: bool = False) -> str:
    """The text we type into the runtime shell to run command and report its exit status.

    The shell here is interactive: a multi-line command would print "> " continuation
    prompts into the output, a trailing "# comment" would swallow what follows it, and
    a line over 4095 bytes is cut off. So the command travels as a base64 file (short
    lines, before the begin marker) and runs with bash; the shell only sees one line.
    Without stdin, bash reads /dev/null so a command that reads input ends instead of
    waiting on the terminal forever. tty_stdin=True (kr sh) leaves stdin on the terminal.
    """
    script = "stty -echo 2>/dev/null\n"
    command = command.replace("\r\n", "\n")  # a CRLF file or PowerShell here-string: bash would see "then\r"
    name = f"/tmp/kr-{uuid.uuid4().hex}"  # nosec B108 - path on the microVM, random name
    script += heredoc(f"{name}.cmd.b64", command.encode("utf-8"))
    run = f"base64 -d {name}.cmd.b64 > {name}.sh && rm -f {name}.cmd.b64 && bash {name}.sh"
    if stdin is not None:
        script += heredoc(f"{name}.in.b64", stdin)
        run = f"base64 -d {name}.in.b64 > {name}.in && rm -f {name}.in.b64 && " + run + f" < {name}.in"
    elif not tty_stdin:
        run += " < /dev/null"
    script += (f"{_begin_cmd(token)}; {run}; KR_S=$?; rm -f {name}.sh {name}.in {name}.cmd.b64 "
               f"{name}.in.b64; (exit $KR_S); {_rc_cmd(token)}; exit\n")
    return script


_WAKE_RETRY_CODES = {"RetryableConflictException", "ThrottlingException", "ServiceUnavailableException",
                     "InternalServerException"}


def parse_json_output(text: str) -> dict | list | None:
    """The first JSON object or array in text, ignoring noise around it (pty output mixes in stderr)."""
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                data, _ = decoder.raw_decode(text, i)
            except ValueError:
                continue
            return data if isinstance(data, (dict, list)) else None
    return None


_TRANSIENT_CODES = frozenset({"ThrottlingException", "ServiceUnavailableException", "InternalServerException",
                              "RetryableConflictException", "ThrottledException", "RequestTimeout"})


def _unreachable(error: BaseException) -> bool:
    """True when no connection to AWS could be made (offline, DNS, connect timeout), unlike a slow answer."""
    load_sdk()
    import botocore.exceptions as boto_errors

    return isinstance(error, boto_errors.ConnectionError) and not isinstance(error, boto_errors.ReadTimeoutError)


def _transient(error: BaseException) -> bool:
    """A failure a reconnecting caller (kr logs --follow) should retry. Login and config errors are not."""
    load_sdk()
    import botocore.exceptions as boto_errors

    if isinstance(error, boto_errors.ClientError):
        meta = error.response.get("ResponseMetadata", {})
        return (error.response.get("Error", {}).get("Code") in _TRANSIENT_CODES
                or meta.get("HTTPStatusCode", 0) >= 500)
    if isinstance(error, boto_errors.BotoCoreError):
        return isinstance(error, (boto_errors.ConnectionError, boto_errors.HTTPClientError))
    return isinstance(error, OSError)


class _PreOpened:
    """A shell being opened on its own thread and event loop while the caller does local work.

    `opened` is a concurrent future of (context manager, shell, guard). run() drives the shell on this loop."""

    used = False

    def __init__(self, remote: Remote):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="kr-preopen", daemon=True)
        self.thread.start()
        self.opened = asyncio.run_coroutine_threadsafe(remote._open_shell(FAST_OPEN_TIMEOUT), self.loop)

    def run(self, coro) -> None:
        self.used = True  # _run_script closes the shell itself
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            while True:  # a wait with no timeout ignores Ctrl+C on Windows: wake up often so it is seen
                try:
                    return future.result(timeout=0.25)
                except concurrent.futures.TimeoutError:
                    continue
        except KeyboardInterrupt:
            future.cancel()  # cancels the task on the loop thread; _run_script's finally closes the shell
            with contextlib.suppress(Exception):
                asyncio.run_coroutine_threadsafe(asyncio.sleep(0.1), self.loop).result(timeout=5)
            raise

    def close(self) -> None:
        """Close the shell if it opened and was not used, then stop the loop. Never raises."""
        try:
            if not self.opened.done():
                self.opened.cancel()
                # the cancel lands on the loop thread; give it a moment to unwind
                asyncio.run_coroutine_threadsafe(asyncio.sleep(0), self.loop).result(timeout=5)
            if not self.used and not self.opened.cancelled() and self.opened.exception() is None:
                shell_cm = self.opened.result()[0]
                asyncio.run_coroutine_threadsafe(_quiet_exit(shell_cm), self.loop).result(timeout=10)
        except Exception:  # noqa: BLE001, S110 - closing must not hide the real error
            pass
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=5)
            if not self.thread.is_alive():
                self.loop.close()


async def _quiet_exit(shell_cm) -> None:
    with contextlib.suppress(Exception):
        await shell_cm.__aexit__(None, None, None)


class Remote:
    """One developer runtime session (one microVM)."""

    _known_up = False  # class defaults, so a Remote built without __init__ (tests) still works
    _open_failed = False
    _pre: _PreOpened | None = None

    def __init__(self, session: boto3.Session, runtime_arn: str, session_id: str, known_up: bool = False):
        self._known_up = known_up  # the caller's hint: the session was used recently, so its microVM is up
        self.boto = session
        self.runtime_arn = runtime_arn
        self.session_id = session_id
        self._woken = False
        self._shells = 0
        self._script_sent = False
        self._http = None

    def wake(self, deadline: float | None = None) -> None:
        """Start (or wake) the microVM over HTTP. Opening the shell on a cold session can time out.

        deadline (time.monotonic) is the end of the caller's whole budget; without one, WAKE_RETRY_SECONDS from now."""
        if self._woken:
            return
        load_sdk()
        from botocore.exceptions import ClientError

        client = self._http_client()
        start = time.monotonic()
        deadline = start + WAKE_RETRY_SECONDS if deadline is None else min(deadline, start + WAKE_RETRY_SECONDS)
        delay = None  # the first pause: 0.5 s for a start conflict (it clears fast), 1 s for throttling
        while True:
            try:
                client.invoke_agent_runtime(agentRuntimeArn=self.runtime_arn, runtimeSessionId=self.session_id,
                                            payload=b"{}")["response"].read()
                break
            except Exception as error:
                if isinstance(error, ClientError):
                    busy = error.response.get("Error", {}).get("Code") in _WAKE_RETRY_CODES
                else:  # ReadTimeout, ConnectionError and similar: the same backoff and deadline
                    busy = _transient(error) and not isinstance(error, KrError)
                if delay is None:
                    conflict = isinstance(error, ClientError) and \
                        error.response.get("Error", {}).get("Code") == "RetryableConflictException"
                    delay = 0.5 if conflict else 1.0
                pause = delay + random.random()  # jitter, so parallel commands don't retry in step
                if _unreachable(error):  # never got an answer from AWS: fail fast
                    deadline = min(deadline, start + WAKE_OFFLINE_SECONDS)
                if not busy or time.monotonic() + pause > deadline:
                    raise
                time.sleep(pause)
                delay = min(delay * 2, 10.0)
        self._woken = True

    def _http_client(self):
        # A cold start can take a minute or two; the session-wide default read timeout is shorter.
        with _CLIENT_LOCK:
            if self._http is None:  # clients are thread safe; one per Remote is enough
                from botocore.config import Config as BotoConfig

                self._http = self.boto.client("bedrock-agentcore", config=BotoConfig(
                    connect_timeout=5, read_timeout=180, retries={"total_max_attempts": 2, "mode": "standard"}))
            return self._http

    def stop(self) -> bool:
        """End the microVM. Returns False if the session had already ended."""
        client = self._http_client()
        try:
            client.stop_runtime_session(agentRuntimeArn=self.runtime_arn, runtimeSessionId=self.session_id)
            return True
        except client.exceptions.ResourceNotFoundException:
            return False
        finally:
            self._woken = False  # the next command has to wake the session again

    def preopen(self) -> None:
        """Start opening a shell on a background thread; the next run() uses it, so the open overlaps local work.

        Only for a session known to be up (a cold one needs the wake first). Never raises: a failed open is
        found by run(), which then opens a shell the usual way. Call close_preopen() when done."""
        if self._pre is not None or not (self._known_up and not self._woken):
            return
        try:
            self._pre = _PreOpened(self)
        except Exception:  # noqa: BLE001 - an optimisation only
            self._pre = None

    def close_preopen(self) -> None:
        """Close a pre-opened shell that run() never used."""
        pre, self._pre = self._pre, None
        if pre is not None:
            pre.close()

    def _client(self):
        load_sdk(runtime=True)
        from bedrock_agentcore.runtime import AgentCoreRuntimeClient

        return AgentCoreRuntimeClient(region=self.boto.region_name, session=self.boto)

    def run(self, command: str, *, stdin: bytes | None = None, tty_stdin: bool = False,
            on_text: Callable[[str], None] | None = None) -> tuple[int, str]:
        """Run a shell command on the microVM. Returns (exit status, output).

        stdin, if given, is written to a temporary file first and piped in.
        on_text, if given, receives output as it arrives.
        tty_stdin keeps the command's stdin on the terminal (for kr sh) instead of /dev/null.
        """
        if stdin is not None and len(stdin) > MAX_STDIN:
            raise KrError(f"That input is {len(stdin) // 1024} KB; the limit is {MAX_STDIN // 1024} KB. "
                          "Shorten the prompt or put the details in a file in the repository.")
        flt = OutputFilter(on_text)
        script = build_script(command, flt.token, stdin, tty_stdin)
        # One budget for the wake and the WebSocket tries together, so the two waits do not add up.
        budget_end = time.monotonic() + WAKE_RETRY_SECONDS
        pre, self._pre = self._pre, None  # a pre-opened shell serves one command only
        try:
            served = False
            if pre is not None:
                try:
                    self._script_sent = False
                    pre.run(self._run_script(script, flt, FAST_OPEN_TIMEOUT, pre.opened))
                    served = True
                except Exception:
                    # A failed early open (or a stale shell) before anything went out: do it the usual way,
                    # which raises the usual errors. Once the script went out, this is the error as ever.
                    if self._script_sent:
                        raise
                    flt = OutputFilter(on_text)
                    script = build_script(command, flt.token, stdin, tty_stdin)
                finally:
                    pre.close()
            fast = self._known_up and not self._woken
            if not fast and not served:
                self.wake(budget_end)
            attempt = 0
            while attempt < RUN_CONNECT_ATTEMPTS and not served:
                self._script_sent = False
                self._open_failed = False
                try:
                    if fast:
                        asyncio.run(self._run_script(script, flt, FAST_OPEN_TIMEOUT))
                    else:
                        asyncio.run(self._run_script(script, flt))
                    break
                except Exception as error:
                    if fast and self._open_failed and not self._script_sent:
                        # The hint was wrong (the session ended) or the runtime is busy: wake it, then retry as before.
                        fast = False
                        self._known_up = False
                        self.wake(budget_end)
                        continue
                    attempt += 1
                    # Only a failure before the first piece of the script went out is safe to retry:
                    # after that the command may already be running.
                    pause = 1.0 + random.random()
                    if (self._script_sent or isinstance(error, KrError) or not _transient(error)
                            or attempt + 1 >= RUN_CONNECT_ATTEMPTS or time.monotonic() + pause > budget_end):
                        raise
                    time.sleep(pause)
        except Exception as error:
            if isinstance(error, KrError) or not _transient(error):
                raise
            if _unreachable(error):  # offline: the plain hint, without the long endpoint URL
                raise KrError(NETWORK_HINT.format(error=type(error).__name__)) from error
            raise KrError(f"The connection to the runtime failed ({type(error).__name__}: {error}).") from error
        if flt.rc is None:
            raise KrError("The connection to the runtime closed before the command finished. "
                          "If it was a job, it is still running: check `ns status`.")
        return flt.rc, flt.text

    async def _open_shell(self, open_timeout: float):
        """Open a shell: (context manager, shell, replay guard)."""
        load_sdk(runtime=True)
        guard = ReplayGuard()
        options: dict = {}
        try:
            from bedrock_agentcore.runtime.shell import ReconnectConfig

            options["reconnect_config"] = ReconnectConfig(reconnect_window=RECONNECT_WINDOW,
                                                          on_reconnect=guard.reconnected)
        except ImportError:  # older SDK: a close code 1001 then ends the command
            pass
        shell_cm = self._client().open_shell(runtime_arn=self.runtime_arn, session_id=self.session_id,
                                             shell_id=str(uuid.uuid4()), **options)
        shell = await _within(shell_cm.__aenter__(), "open a shell on the runtime", open_timeout, "open")
        return shell_cm, shell, guard

    async def _run_script(self, script: str, flt: OutputFilter, open_timeout: float | None = None,
                          opened=None) -> None:
        load_sdk(runtime=True)
        from bedrock_agentcore.runtime.shell import ShellChannel

        first = self._shells == 0
        try:
            if opened is not None:  # the shell was opened early, on another thread's loop
                shell_cm, shell, guard = await asyncio.wrap_future(opened)
            else:
                shell_cm, shell, guard = await self._open_shell(SHELL_TIMEOUT if open_timeout is None
                                                                else open_timeout)
        except BaseException:
            self._open_failed = True
            raise
        self._shells += 1  # only a shell that opened counts: a failed fast open leaves the next one "first"
        ready, begun = asyncio.Event(), asyncio.Event()
        reader = asyncio.create_task(self._read(shell, flt, guard, ready, begun, ShellChannel))
        try:
            # 1. Wait until the shell is alive, using a tiny probe, before sending anything big.
            # Later shells of this process send the probe and the first piece together: the session is up,
            # so a big frame cannot stall a starting shell (the reason the first shell goes one step at a time).
            pieces = split_script(script)
            probe = _ready_cmd(flt.token) + "\n"
            if not first and pieces:
                self._script_sent = True
                await _within(shell.send(probe + pieces.pop(0)), "send the ready check to the runtime",
                              SEND_TIMEOUT, "send")
            else:
                await _within(shell.send(probe), "send the ready check to the runtime", SEND_TIMEOUT, "send")
            if not await _wait_for_event(ready, reader, READY_TIMEOUT_FIRST if first else READY_TIMEOUT,
                                         "get a reply from the shell on the runtime", "ready"):
                return
            # 2. Send the script in small pieces. The reader task keeps draining output meanwhile.
            for piece in pieces:
                self._script_sent = True
                await _within(shell.send(piece), "send the command to the runtime", SEND_TIMEOUT, "send")
            # 3. Until the command starts, silence means the shell isn't working. After that,
            # a quiet job is normal; WebSocket pings catch a dead connection.
            if not await _wait_for_event(begun, reader, BEGIN_TIMEOUT, "start the command on the runtime",
                                         "begin"):
                return
            await reader
        finally:
            if not reader.done():
                reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            with contextlib.suppress(Exception):  # closing must not hide the real error
                await shell_cm.__aexit__(None, None, None)

    @staticmethod
    async def _read(shell, flt: OutputFilter, guard: ReplayGuard, ready: asyncio.Event,
                    begun: asyncio.Event, channels) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        probe = ready_marker(flt.token)
        epoch = guard.epoch
        seen = ""  # output before the ready probe was answered
        async for frame in shell:
            if frame.channel in (channels.STATUS, channels.CLOSE):
                return
            if frame.channel not in (channels.STDOUT, channels.STDERR):
                continue
            if guard.epoch != epoch:  # once per reconnect: the replay restarts at a new byte offset
                epoch = guard.epoch
                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            text = guard.feed(decoder.decode(frame.payload))
            if not ready.is_set():
                seen = (seen + text)[-(len(probe) + 4096):]
                idx = seen.find(probe)
                if idx < 0:
                    continue
                ready.set()
                text = seen[idx + len(probe):]
            done = flt.feed(text)
            if flt.started:
                begun.set()
            if done:
                return

    def run_json(self, command: str, *, stdin: bytes | None = None) -> dict | list:
        """Run a kr-remote command that prints one JSON document."""
        rc, out = self.run(command, stdin=stdin)
        text = out.strip()
        data = parse_json_output(text)
        if data is None:
            raise KrError(f"Unexpected output from the runtime (exit {rc}):\n{text[-2000:]}")
        if isinstance(data, dict) and data.get("ok") is False:
            raise KrError(data.get("error") or f"The runtime command failed (exit {rc}).")
        return data

    def interactive(self, command: str) -> None:
        """Attach the local terminal to command (normally tmux) on the microVM."""
        from .console import attach

        self.wake()
        asyncio.run(attach(self._client(), self.runtime_arn, self.session_id, command))
