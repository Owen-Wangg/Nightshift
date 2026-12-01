"""
Windows client for Kiro on AgentCore Runtime.

Prompts run as detached jobs inside the microVM (tmux), so closing this window,
pressing Ctrl+C or losing the network does not stop them. Logs are kept on the
shared /mnt/s3files storage.

Usage:
    python connect_win.py --prompt "Fix the bug in main.py"        # run and follow output
    python connect_win.py --prompt "Long refactor" --bg            # start and return
    python connect_win.py --session <id> --logs                    # follow a job's output
    python connect_win.py --status                                 # list recent jobs
    python connect_win.py --session <id> --resume --prompt "..."   # follow-up in the same conversation
    python connect_win.py --interactive [--session <id>]           # live kiro-cli (Ctrl+B then D to detach)
    python connect_win.py --cmd "ls /mnt/s3files/"                 # raw shell command
"""

import argparse
import asyncio
import base64
import json
import os
import shutil
import sys
import threading
import uuid

from bedrock_agentcore.runtime import AgentCoreRuntimeClient
from bedrock_agentcore.runtime.shell import ShellChannel, ShellSession


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
def _default_region() -> str:
    """AWS_REGION if set, else the region deploy.py saved in runtime_config.json."""
    try:
        with open(os.path.join(SCRIPT_DIR, "runtime_config.json")) as f:
            saved = json.load(f).get("region")
    except (OSError, ValueError):
        saved = None
    return os.environ.get("AWS_REGION") or saved or "us-west-2"


REGION = _default_region()

# Printed by the remote shell right before the real output. It is split in the
# command we send ("__KIRO_BEG""IN__"), so the shell's echo of that command does
# not match and the prompt/echo noise before it is dropped.
BEGIN_MARKER = "__KIRO_BEGIN__"
BEGIN_COMMAND = 'stty -echo 2>/dev/null; echo __KIRO_BEG""IN__; '


def load_config() -> dict:
    config_path = os.path.join(SCRIPT_DIR, "runtime_config.json")
    try:
        with open(config_path) as f:
            return json.load(f)
    except FileNotFoundError:
        print("Error: runtime_config.json not found. Run deploy.py first.")
        sys.exit(1)


def shell_quote(text: str) -> str:
    """Quote text as a single-quoted POSIX shell argument."""
    return "'" + text.replace("'", "'\\''") + "'"


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def wake_session(runtime_arn: str, session_id: str) -> None:
    """Start (or wake) the microVM over HTTP first. Opening the WebSocket shell
    on a cold session can time out during the handshake while the microVM boots."""
    import boto3
    from botocore.config import Config

    boto3.client("bedrock-agentcore", region_name=REGION, config=Config(read_timeout=300)).invoke_agent_runtime(
        agentRuntimeArn=runtime_arn, runtimeSessionId=session_id, payload=b"{}"
    )["response"].read()


async def stream_output(shell: ShellSession, command: str) -> None:
    """Run a command and print its output, minus the shell prompt and echo."""
    await shell.send(f"{BEGIN_COMMAND}{command}; exit\n")
    started = False
    pending = ""
    async for frame in shell:
        if frame.channel in (ShellChannel.STATUS, ShellChannel.CLOSE):
            break
        if frame.channel not in (ShellChannel.STDOUT, ShellChannel.STDERR):
            continue
        text = frame.text
        if not started:
            pending += text
            idx = pending.find(BEGIN_MARKER)
            if idx < 0:
                continue
            started = True
            text = pending[idx + len(BEGIN_MARKER):].lstrip("\r\n")
            pending = ""
        target = sys.stderr if frame.channel == ShellChannel.STDERR else sys.stdout
        print(text.replace("logout\r\n", "").replace("logout\n", ""), end="", file=target, flush=True)


# ---------------------------------------------------------------- interactive


class WindowsRawConsole:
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

    def __enter__(self):
        k32, ct = self._k32, self._ctypes
        if not (k32.GetConsoleMode(self._hin, ct.byref(self._in_mode))
                and k32.GetConsoleMode(self._hout, ct.byref(self._out_mode))):
            raise RuntimeError("Interactive mode needs a real console window (Windows Terminal or PowerShell).")
        self._in_cp, self._out_cp = k32.GetConsoleCP(), k32.GetConsoleOutputCP()
        raw_in = (self._in_mode.value & ~(self.ENABLE_PROCESSED_INPUT | self.ENABLE_LINE_INPUT | self.ENABLE_ECHO_INPUT)) \
            | self.ENABLE_VIRTUAL_TERMINAL_INPUT
        vt_out = self._out_mode.value | self.ENABLE_VIRTUAL_TERMINAL_PROCESSING | self.DISABLE_NEWLINE_AUTO_RETURN
        if not (k32.SetConsoleMode(self._hin, raw_in) and k32.SetConsoleMode(self._hout, vt_out)):
            raise RuntimeError("This console does not support virtual terminal mode. Use Windows Terminal.")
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
        if not self._k32.ReadConsoleW(self._hin, buf, 1024, self._ctypes.byref(count), None):
            return b""
        text = buf[: count.value]
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


async def interactive_tmux(shell: ShellSession) -> None:
    """Attach to (or create) a tmux session running interactive kiro-cli."""
    loop = asyncio.get_running_loop()
    with WindowsRawConsole() as console:
        size = shutil.get_terminal_size()
        await shell.resize(size.columns, size.lines)
        await shell.send("exec tmux new-session -A -s kiro /app/run.sh\n")

        # ReadConsoleW blocks until the next key. Read in a daemon thread, not the
        # default executor: asyncio.run() waits for executor threads on exit, so a
        # blocked read would keep the client open after tmux detaches.
        keys: asyncio.Queue = asyncio.Queue()

        def read_keys():
            while True:
                data = console.read()
                if data:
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
                await asyncio.sleep(1)
                new = shutil.get_terminal_size()
                if new != size:
                    size = new
                    await shell.resize(size.columns, size.lines)

        tasks = [asyncio.create_task(pump_input()), asyncio.create_task(watch_resize())]
        out = sys.stdout.buffer
        try:
            async for frame in shell:
                if frame.channel in (ShellChannel.STDOUT, ShellChannel.STDERR):
                    out.write(frame.payload)
                    out.flush()
                elif frame.channel in (ShellChannel.STATUS, ShellChannel.CLOSE):
                    break
        finally:
            for task in tasks:
                task.cancel()
    print()


# ------------------------------------------------------------------------ main


async def run(args) -> None:
    config = load_config()
    runtime_arn = config["runtime_arn"]

    if args.stop:
        stop_session(runtime_arn, args.session)
        return

    # --status reads shared storage only, so any session works; reuse one to avoid extra microVMs.
    session_id = args.session or ("status-" + "0" * 33 if args.status else str(uuid.uuid4()))

    wake_session(runtime_arn, session_id)
    client = AgentCoreRuntimeClient(region=REGION)
    if not args.status:
        print(f"Session: {session_id}\n", file=sys.stderr)

    model_args = f" --model {shell_quote(args.model)}" if args.model else ""
    follow_hint = f"python connect_win.py --session {session_id} --logs"

    async with client.open_shell(runtime_arn=runtime_arn, session_id=session_id, shell_id=str(uuid.uuid4())) as shell:
        if args.interactive:
            await interactive_tmux(shell)
            print(f"Detached. Reattach with: python connect_win.py --session {session_id} --interactive")
            return
        if args.status:
            await stream_output(shell, "/app/job.sh status")
            return
        if args.logs:
            await stream_output(shell, f"/app/job.sh logs {shell_quote(session_id)} --follow")
        elif args.prompt:
            mode = "resume" if args.resume else "chat"
            start = f"echo {b64(args.prompt)} | base64 -d | /app/job.sh start {shell_quote(session_id)} {mode}{model_args}"
            if args.bg:
                await stream_output(shell, start)
                print(f"\nRunning in the background. Follow it with:\n  {follow_hint}")
                print(f"When it's done, stop the session to save cost:\n  python connect_win.py --session {session_id} --stop")
                return
            print("Ctrl+C stops watching; the task keeps running.\n", file=sys.stderr)
            await stream_output(shell, f"{start} && /app/job.sh logs {shell_quote(session_id)} --follow")
        else:
            await stream_output(shell, args.cmd)
            return

    print("\nTo send a follow-up in this conversation:")
    print(f'  python connect_win.py --session {session_id} --resume --prompt "<your follow-up>"')
    print("Done with it? Stop the session now instead of waiting for the idle timeout:")
    print(f"  python connect_win.py --session {session_id} --stop")


def stop_session(runtime_arn: str, session_id: str) -> None:
    """End a session's microVM now. Files on /mnt/s3files and pushed branches are kept."""
    import boto3

    client = boto3.client("bedrock-agentcore", region_name=REGION)
    try:
        client.stop_runtime_session(agentRuntimeArn=runtime_arn, runtimeSessionId=session_id)
        print(f"Stopped session {session_id}. Its job logs stay in /mnt/s3files/jobs/{session_id}/.")
    except client.exceptions.ResourceNotFoundException:
        print(f"Session {session_id} has already ended.")


def aws_login_hint(error: Exception) -> str | None:
    """A one-line fix for expired or missing AWS credentials, or None for other errors."""
    import botocore.exceptions as be

    login_errors = (be.TokenRetrievalError, be.SSOTokenLoadError, be.UnauthorizedSSOTokenError,
                    be.SSOError, be.NoCredentialsError)
    profile = os.environ.get("AWS_PROFILE", "default")
    if isinstance(error, be.ProfileNotFound):
        return f"AWS profile '{profile}' not found. Set $env:AWS_PROFILE to a profile in ~/.aws/config."
    if isinstance(error, login_errors) or "token has expired" in str(error).lower():
        return f"Your AWS login has expired or is missing. Run: aws sso login --profile {profile}"
    return None


def main():
    # The Windows console defaults to cp1252; agent output (progress bars, emoji) would crash print().
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Connect to Kiro on AgentCore (Windows)")
    parser.add_argument("--session", help="Runtime session ID (reuse the same microVM and job)")
    parser.add_argument("--prompt", help="Run a prompt as a job and follow its output")
    parser.add_argument("--bg", action="store_true", help="With --prompt: start the job and return immediately")
    parser.add_argument("--resume", action="store_true", help="With --session and --prompt: continue the last conversation")
    parser.add_argument("--logs", action="store_true", help="With --session: show or follow the job's output")
    parser.add_argument("--status", action="store_true", help="List recent jobs")
    parser.add_argument("--interactive", action="store_true", help="Live kiro-cli in tmux (Ctrl+B then D to detach)")
    parser.add_argument("--stop", action="store_true", help="With --session: end the session's microVM now")
    parser.add_argument("--cmd", help="Run a raw shell command on the microVM")
    parser.add_argument("--model", help="Model ID (e.g. auto, claude-sonnet-4-5)")
    args = parser.parse_args()

    modes = [bool(args.prompt), bool(args.cmd), args.logs, args.status, args.interactive, args.stop]
    if sum(modes) != 1:
        parser.error("choose exactly one of --prompt, --cmd, --logs, --status, --interactive or --stop")
    if args.resume and not (args.session and args.prompt):
        parser.error("--resume needs --session <id> and --prompt")
    if (args.logs or args.stop) and not args.session:
        parser.error("--logs and --stop need --session <id>")
    if args.bg and not args.prompt:
        parser.error("--bg needs --prompt")

    try:
        asyncio.run(run(args))
    except RuntimeError as error:
        sys.exit(f"Error: {error}")
    except KeyboardInterrupt:
        if args.prompt or args.logs:
            print("\nStopped watching. The task is still running; use --logs to check on it.")
        else:
            print("\nDisconnecting...")
    except Exception as error:
        hint = aws_login_hint(error)
        if hint is None:
            raise
        sys.exit(f"Error: {hint}")


if __name__ == "__main__":
    main()
