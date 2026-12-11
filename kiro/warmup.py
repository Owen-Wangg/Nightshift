"""Disk warm-up for the AgentCore Runtime build warmup hook (POST /warmup, healthcheck.py).

AgentCore V2 restores a microVM from a lazily loaded disk, so the first run of claude, git, python
and uv pays for loading their files. During the hook's "disk" call this script touches what a job
uses, most important first, inside a hard total budget. A step that fails or times out is logged and
skipped; the script always exits 0. Every step logs "[warmup] <name> <seconds>s <result>" to stderr.
"""

import os
import shutil
import subprocess  # nosec B404 - runs fixed local tools
import sys
import tempfile
import time

BUDGET_SECONDS = float(os.environ.get("KR_WARMUP_BUDGET", "90"))
STEP_SECONDS = 30.0
KR_PYTHON = "/opt/kr/bin/python"
KR_REMOTE = "/app/kr-remote"
IMPORTS = "import ssl, json, sqlite3, asyncio"
_deadline = time.monotonic() + BUDGET_SECONDS


def remaining() -> float:
    return _deadline - time.monotonic()


def log(name: str, started: float, result: str) -> None:
    print(f"[warmup] {name} {time.monotonic() - started:.1f}s {result}", file=sys.stderr, flush=True)


def step(name, fn) -> None:
    started = time.monotonic()
    if remaining() <= 0:
        log(name, started, "skipped: budget used up")
        return
    try:
        log(name, started, "ok" if fn() is not False else "failed")
    except Exception as error:  # noqa: BLE001 - a failed step must never stop the next one
        log(name, started, f"failed: {type(error).__name__}: {error}")


def run(args, cwd=None) -> bool:
    """Run a command with output discarded; the timeout is the step cap or what is left of the budget."""
    if not shutil.which(args[0]) and not os.path.exists(args[0]):
        return False
    try:
        result = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL,  # nosec B603
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=max(1.0, min(STEP_SECONDS, remaining())), check=False)
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def read_file(path: str) -> None:
    with open(path, "rb") as handle:
        while handle.read(1 << 20) and remaining() > 0:
            pass


def warm_claude() -> bool:
    found = shutil.which("claude")
    if not found:
        return False
    read_file(os.path.realpath(found))
    return run([found, "--version"])


def warm_job_start(tmp: str) -> bool:
    """What kr-remote and run.sh run at job start, against a throwaway repo."""
    repo, tree = os.path.join(tmp, "repo"), os.path.join(tmp, "tree")
    git = ["git", "-c", "user.name=warmup", "-c", "user.email=warmup@localhost"]
    os.makedirs(repo)
    run(["git", "init", "-q", repo])
    run(git + ["-C", repo, "commit", "-q", "--allow-empty", "-m", "warmup"])
    run(git + ["-C", repo, "worktree", "add", "-q", "--detach", tree])
    run(git + ["-C", repo, "worktree", "remove", "--force", tree])
    run([KR_PYTHON, "-s", "-E", "-c", "import boto3"])
    run([KR_PYTHON, "-s", "-E", KR_REMOTE, "status"], cwd=tmp)
    return True


def warm_python(version: str) -> bool:
    return run(["uv", "run", "--no-project", "--python", version, "python", "-c", IMPORTS])


def warm_tmux() -> bool:
    name = "kr-warmup"
    ok = run(["tmux", "new-session", "-d", "-s", name, "sleep", "1"])
    run(["tmux", "kill-session", "-t", name])
    return ok


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="kr-warmup-") as tmp:
        step("claude", warm_claude)
        step("job-start", lambda: warm_job_start(tmp))
        step("python3.12", lambda: warm_python("3.12"))
        step("python3.10", lambda: warm_python("3.10"))
        step("tmux", warm_tmux)
        step("node", lambda: run(["node", "--version"]))
        step("kiro-cli", lambda: run(["kiro-cli", "--version"]))
    print(f"[warmup] done {BUDGET_SECONDS - remaining():.1f}s", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
