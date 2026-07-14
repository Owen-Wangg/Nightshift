"""
Windows-compatible connect script for Kiro on AgentCore Runtime.
Supports --cmd and --prompt modes (no interactive PTY on Windows).

Usage:
    python connect_win.py --cmd "ls /mnt/s3files/"
    python connect_win.py --prompt "Build a REST API"
"""

import argparse
import asyncio
import json
import os
import sys
import uuid

from bedrock_agentcore.runtime import AgentCoreRuntimeClient
from bedrock_agentcore.runtime.shell import ShellChannel, ShellSession


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REGION = os.environ.get("AWS_REGION", "ca-central-1")


def load_config() -> dict:
    config_path = os.path.join(SCRIPT_DIR, "runtime_config.json")
    try:
        with open(config_path) as f:
            return json.load(f)
    except FileNotFoundError:
        print("Error: runtime_config.json not found. Run deploy.py first.")
        sys.exit(1)


async def stream_output(shell: ShellSession, initial_cmd: str):
    await shell.send(initial_cmd)

    async for frame in shell:
        if frame.channel == ShellChannel.STDOUT:
            print(frame.text, end="", flush=True)
        elif frame.channel == ShellChannel.STDERR:
            print(frame.text, end="", file=sys.stderr, flush=True)
        elif frame.channel == ShellChannel.STATUS:
            break
        elif frame.channel == ShellChannel.CLOSE:
            break


async def run(args):
    config = load_config()
    runtime_arn = config["runtime_arn"]

    session_id = args.session or str(uuid.uuid4())
    shell_id = str(uuid.uuid4())

    client = AgentCoreRuntimeClient(region=REGION)

    print("Connecting to AgentCore Runtime...")
    print(f"  Runtime: {runtime_arn}")
    print(f"  Session: {session_id}")
    print()

    model_flag = f" --model {args.model}" if args.model else ""

    async with client.open_shell(
        runtime_arn=runtime_arn,
        session_id=session_id,
        shell_id=shell_id,
    ) as shell:
        if args.prompt:
            safe_prompt = args.prompt.replace("'", "'\\''")
            cmd = f"/app/run.sh{model_flag} chat '{safe_prompt}'; exit\n"
            print(f"Running prompt: {args.prompt}\n")
            await stream_output(shell, cmd)
        elif args.cmd:
            cmd = f"{args.cmd}; exit\n"
            print(f"Running command: {args.cmd}\n")
            await stream_output(shell, cmd)
        else:
            print("ERROR: On Windows, you must use --cmd or --prompt mode.")
            print("  Interactive PTY requires WSL/Linux.")
            print()
            print("Examples:")
            print('  python connect_win.py --cmd "ls /mnt/s3files/"')
            print('  python connect_win.py --prompt "Fix the bug in main.py"')
            sys.exit(1)

    print(f"\nTo reconnect: python connect_win.py --session {session_id}")


def main():
    parser = argparse.ArgumentParser(description="Connect to Kiro on AgentCore (Windows)")
    parser.add_argument("--session", help="Runtime session ID (reuse same microVM)")
    parser.add_argument("--prompt", help="Run a prompt in headless mode")
    parser.add_argument("--cmd", help="Run a raw shell command on the microVM")
    parser.add_argument("--model", help="Model ID (e.g. auto, claude-sonnet-4-5)")
    args = parser.parse_args()

    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nDisconnecting...")


if __name__ == "__main__":
    main()
