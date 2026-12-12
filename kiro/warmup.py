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
# Where kr-remote keeps its repo cache, workspaces and job folders (the same defaults as kiro/kr-remote).
REPO_CACHE = os.environ.get("KR_REPO_CACHE", "/home/agent/repos")
WORK_ROOT = os.environ.get("KR_WORK_ROOT", "/home/agent/work")
JOBS_DIR = os.environ.get("KR_JOBS_DIR", "/mnt/s3files/jobs")
# What the first `kr exec` job runs in Python: both boto3 clients (the S3 one in kr-remote, the Token Vault one in
# the git credential helper) are built, which reads the botocore service models and endpoint rules from disk.
BOTO_CLIENTS = (
    "import os, boto3, urllib3, tarfile, zlib\n"
    "from concurrent.futures import ThreadPoolExecutor\n"
    "region = os.environ.get('AWS_REGION') or 'us-west-2'\n"
    "boto3.client('s3', region_name=region)\n"
    "boto3.client('bedrock-agentcore', region_name=region)\n"
)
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


def warm_cold_dirs() -> bool:
    """Create the folders the first job would create, and touch the shared job folder (a network mount)."""
    for path in (REPO_CACHE, WORK_ROOT):
        os.makedirs(path, exist_ok=True)
    try:
        with os.scandir(JOBS_DIR) as entries:
            next(entries, None)
    except OSError:
        pass  # not mounted yet: the first job pays for it, as before
    return True


def warm_boto_clients() -> bool:
    return run([KR_PYTHON, "-s", "-E", "-c", BOTO_CLIENTS])


def warm_exec_git(tmp: str) -> bool:
    """The git calls of an exec job (bare cache, bundle verify and import, update-ref, checkout, clean) on a
    throwaway repository, and the files git reads for an https fetch. No network and no real repository."""
    git = ["git", "-c", "user.name=warmup", "-c", "user.email=warmup@localhost"]
    src, cache, tree = (os.path.join(tmp, name) for name in ("src", "cache.git", "exec-tree"))
    bundle = os.path.join(tmp, "job.bundle")
    run(["git", "init", "-q", src])
    run(git + ["-C", src, "commit", "-q", "--allow-empty", "-m", "warmup"])
    run(git + ["-C", src, "branch", "-f", "kr-warm"])
    run(["git", "init", "--bare", "--quiet", cache])
    run(["git", "remote", "add", "upstream", "https://github.com/warmup/warmup"], cwd=cache)
    run(["git", "config", "remote.upstream.followRemoteHEAD", "always"], cwd=cache)
    run(["git", "remote"], cwd=cache)
    run(["git", "-C", src, "bundle", "create", "-q", bundle, "kr-warm"])
    run(["git", "bundle", "verify", bundle], cwd=cache)
    run(["git", "fetch", "--quiet", bundle, "+kr-warm:refs/kr/jobs/warm"], cwd=cache)
    run(["git", "rev-parse", "refs/kr/jobs/warm"], cwd=cache)
    run(["git", "cat-file", "-e", "refs/kr/jobs/warm^{commit}"], cwd=cache)
    run(["git", "update-ref", "refs/kr/jobs/warm2", "refs/kr/jobs/warm"], cwd=cache)
    run(git + ["worktree", "add", "-q", "--detach", "--force", tree, "refs/kr/jobs/warm"], cwd=cache)
    run(["git", "checkout", "--quiet", "--force", "--detach", "refs/kr/jobs/warm"], cwd=tree)
    run(["git", "clean", "-ffdxq"], cwd=tree)
    run(["git", "worktree", "remove", "--force", tree], cwd=cache)
    # The https transport is only read, never started: it would need the network.
    exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True,  # nosec B603 B607
                               timeout=10, check=False).stdout.strip()
    for name in ("git-remote-https", "git-http-fetch", "git-fetch-pack", "git-index-pack"):
        try:
            read_file(os.path.join(exec_path, name))
        except OSError:
            pass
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
        step("cold-dirs", warm_cold_dirs)
        step("cold-boto", warm_boto_clients)
        step("cold-git", lambda: warm_exec_git(tmp))
        step("python3.12", lambda: warm_python("3.12"))
        step("python3.10", lambda: warm_python("3.10"))
        step("tmux", warm_tmux)
        step("node", lambda: run(["node", "--version"]))
        step("kiro-cli", lambda: run(["kiro-cli", "--version"]))
    print(f"[warmup] done {BUDGET_SECONDS - remaining():.1f}s", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
