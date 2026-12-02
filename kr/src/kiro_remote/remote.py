"""Talking to a developer's AgentCore runtime: sessions and the runtime shell."""

from __future__ import annotations

import asyncio
import base64
import codecs
import json
import random
import re
import time
import uuid
from collections.abc import Callable

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from .config import KrError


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
# The SDK refuses frames over 64 KB; send the script in pieces well below that.
SEND_LIMIT = 32000
MAX_STDIN = 512 * 1024


def split_script(script: str, limit: int = SEND_LIMIT) -> list[str]:
    """Cut a script into pieces of at most limit bytes, at line boundaries."""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for line in script.splitlines(keepends=True):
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
# How long opening the shell, or getting the first output from it, may take.
SHELL_TIMEOUT = 90
# AgentCore answers "Session operation in progress, please retry" when several kr commands wake the
# same cold session at once (for example three kr exec --bg in a row). They all get through if they retry.
WAKE_RETRY_SECONDS = 150


async def _within(awaitable, what: str):
    try:
        return await asyncio.wait_for(awaitable, SHELL_TIMEOUT)
    except asyncio.TimeoutError:
        raise KrError(f"Couldn't {what} within {SHELL_TIMEOUT} seconds. Check your internet connection "
                      "and try again. Jobs that already started keep running; check them with `kr status`.") from None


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
        # Hold back a tail that could be the start of the RC marker.
        safe = len(self.pending) - (len(self.rc_prefix) + 8)
        if safe > 0:
            self._emit(self.pending[:safe])
            self.pending = self.pending[safe:]
        return False

    def _emit(self, text: str) -> None:
        if not text:
            return
        self.captured.append(text)
        if self.on_text:
            self.on_text(text)

    @property
    def text(self) -> str:
        return "".join(self.captured)


class Remote:
    """One developer runtime session (one microVM)."""

    def __init__(self, session: boto3.Session, runtime_arn: str, session_id: str):
        self.boto = session
        self.runtime_arn = runtime_arn
        self.session_id = session_id
        self._woken = False

    def wake(self) -> None:
        """Start (or wake) the microVM over HTTP. Opening the shell on a cold session can time out."""
        if self._woken:
            return
        # A cold start can take a minute or two; the session-wide default read timeout is shorter.
        client = self.boto.client("bedrock-agentcore",
                                  config=BotoConfig(read_timeout=180, retries={"total_max_attempts": 2}))
        deadline = time.monotonic() + WAKE_RETRY_SECONDS
        delay = 1.0
        while True:
            try:
                client.invoke_agent_runtime(agentRuntimeArn=self.runtime_arn, runtimeSessionId=self.session_id,
                                            payload=b"{}")["response"].read()
                break
            except ClientError as error:
                busy = error.response.get("Error", {}).get("Code") == "RetryableConflictException"
                if not busy or time.monotonic() + delay > deadline:
                    raise
                time.sleep(delay + random.random())  # jitter, so parallel commands don't retry in step
                delay = min(delay * 2, 10.0)
        self._woken = True

    def stop(self) -> bool:
        """End the microVM. Returns False if the session had already ended."""
        client = self.boto.client("bedrock-agentcore")
        try:
            client.stop_runtime_session(agentRuntimeArn=self.runtime_arn, runtimeSessionId=self.session_id)
            return True
        except client.exceptions.ResourceNotFoundException:
            return False

    def _client(self):
        from bedrock_agentcore.runtime import AgentCoreRuntimeClient

        return AgentCoreRuntimeClient(region=self.boto.region_name, session=self.boto)

    def run(self, command: str, *, stdin: bytes | None = None,
            on_text: Callable[[str], None] | None = None) -> tuple[int, str]:
        """Run a shell command on the microVM. Returns (exit status, output).

        stdin, if given, is written to a temporary file first and piped in.
        on_text, if given, receives output as it arrives.
        """
        if stdin is not None and len(stdin) > MAX_STDIN:
            raise KrError(f"That input is {len(stdin) // 1024} KB; the limit is {MAX_STDIN // 1024} KB. "
                          "Shorten the prompt or put the details in a file in the repository.")
        self.wake()
        flt = OutputFilter(on_text)
        # The shell here is interactive: a multi-line command would print "> " continuation
        # prompts into the output, a trailing "# comment" would swallow what follows it, and
        # a line over 4095 bytes is cut off. So the command travels as a base64 file (short
        # lines, before the begin marker) and runs with bash; the shell only sees one line.
        script = "stty -echo 2>/dev/null\n"
        name = f"/tmp/kr-{uuid.uuid4().hex}"  # nosec B108 - path on the microVM, random name
        script += heredoc(f"{name}.cmd.b64", command.encode("utf-8"))
        run = f"base64 -d {name}.cmd.b64 > {name}.sh && rm -f {name}.cmd.b64 && bash {name}.sh"
        if stdin is not None:
            script += heredoc(f"{name}.in.b64", stdin)
            run = f"base64 -d {name}.in.b64 > {name}.in && rm -f {name}.in.b64 && " + run + f" < {name}.in"
        script += (f"{_begin_cmd(flt.token)}; {run}; KR_S=$?; rm -f {name}.sh {name}.in {name}.cmd.b64 "
                   f"{name}.in.b64; (exit $KR_S); {_rc_cmd(flt.token)}; exit\n")
        asyncio.run(self._run_script(script, flt))
        if flt.rc is None:
            raise KrError("The connection to the runtime closed before the command finished. "
                          "If it was a job, it is still running: check `kr status`.")
        return flt.rc, flt.text

    async def _run_script(self, script: str, flt: OutputFilter) -> None:
        from bedrock_agentcore.runtime.shell import ShellChannel

        shell_cm = self._client().open_shell(runtime_arn=self.runtime_arn, session_id=self.session_id,
                                             shell_id=str(uuid.uuid4()))
        shell = await _within(shell_cm.__aenter__(), "open a shell on the runtime")
        try:
            for piece in split_script(script):
                await shell.send(piece)
            frames = shell.__aiter__()
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            while True:
                # Until the command starts, silence means the shell isn't working. After
                # that, a quiet job is normal; WebSocket pings catch a dead connection.
                step = frames.__anext__()
                try:
                    frame = await (step if flt.started else _within(step, "start the command on the runtime"))
                except StopAsyncIteration:
                    break
                if frame.channel in (ShellChannel.STATUS, ShellChannel.CLOSE):
                    break
                if frame.channel in (ShellChannel.STDOUT, ShellChannel.STDERR) and \
                        flt.feed(decoder.decode(frame.payload)):
                    break
        finally:
            await shell_cm.__aexit__(None, None, None)

    def run_json(self, command: str, *, stdin: bytes | None = None) -> dict | list:
        """Run a kr-remote command that prints one JSON document."""
        rc, out = self.run(command, stdin=stdin)
        text = out.strip()
        start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
        try:
            data = json.loads(text[start:]) if start >= 0 else None
        except ValueError:
            data = None
        if data is None:
            raise KrError(f"Unexpected output from the runtime (exit {rc}):\n{text[-2000:]}")
        if isinstance(data, dict) and data.get("ok") is False and data.get("error"):
            raise KrError(data["error"])
        return data

    def interactive(self, command: str) -> None:
        """Attach the local terminal to command (normally tmux) on the microVM."""
        from .console import attach

        self.wake()
        asyncio.run(attach(self._client(), self.runtime_arn, self.session_id, command))
