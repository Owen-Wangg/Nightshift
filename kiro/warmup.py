"""Disk warm-up for the AgentCore Runtime build warmup hook (POST /warmup, healthcheck.py).

AgentCore V2 restores a microVM from a lazily loaded disk, so the first run of claude, git, python
and uv pays for loading their files. During the hook's "disk" call this script touches what a job
uses, most important first, inside a hard total budget. A step that fails or times out is logged and
skipped; the script always exits 0. Every step logs "[warmup] <name> <seconds>s <result>" to stderr.
"""

import os
import shutil
import signal
import subprocess  # nosec B404 - runs fixed local tools
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

BUDGET_SECONDS = float(os.environ.get("NS_WARMUP_BUDGET", "90"))
STEP_SECONDS = 30.0
NS_PYTHON = "/opt/ns/bin/python"
NS_REMOTE = "/app/ns-remote"
WORKERS = 8
GUARD_HOOK = "/" + "/".join(("opt", "ns", "guard", "hooks", "run-guard.sh"))
GUARD_JSON = '{"hook_event_name": "preToolUse", "tool_name": "fs_read", "tool_input": {}}'
IMPORTS = "import ssl, json, sqlite3, asyncio"
# Where ns-remote keeps its repo cache, workspaces and job folders (the same defaults as kiro/ns-remote).
REPO_CACHE = os.environ.get("NS_REPO_CACHE", "/home/agent/repos")
WORK_ROOT = os.environ.get("NS_WORK_ROOT", "/home/agent/work")
JOBS_DIR = os.environ.get("NS_JOBS_DIR", "/mnt/s3files/jobs")
# What the first `ns exec` job runs in Python: both boto3 clients (the S3 one in ns-remote, the Token Vault one in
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


def run(args, cwd=None, stdin_text=None, strict=False) -> bool:
    """Run a command with output discarded; the timeout is the step cap or what is left of the budget.
    strict: never wait past the deadline (no 1 s minimum); a spent budget is a failed step."""
    if not shutil.which(args[0]) and not os.path.exists(args[0]):
        return False
    if strict and remaining() <= 0:
        return False
    try:
        result = subprocess.run(args, cwd=cwd, input=stdin_text,  # nosec B603
                                stdin=None if stdin_text is not None else subprocess.DEVNULL,
                                text=stdin_text is not None, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=(max(0.1, min(STEP_SECONDS, remaining())) if strict
                                         else max(1.0, min(STEP_SECONDS, remaining()))), check=False)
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
    """What ns-remote and run.sh run at job start, against a throwaway repo."""
    repo, tree = os.path.join(tmp, "repo"), os.path.join(tmp, "tree")
    git = ["git", "-c", "user.name=warmup", "-c", "user.email=warmup@localhost"]
    os.makedirs(repo)
    run(["git", "init", "-q", repo])
    run(git + ["-C", repo, "commit", "-q", "--allow-empty", "-m", "warmup"])
    run(git + ["-C", repo, "worktree", "add", "-q", "--detach", tree])
    run(git + ["-C", repo, "worktree", "remove", "--force", tree])
    run([NS_PYTHON, "-s", "-E", "-c", "import boto3"])
    run([NS_PYTHON, "-s", "-E", NS_REMOTE, "status"], cwd=tmp)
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
    return run([NS_PYTHON, "-s", "-E", "-c", BOTO_CLIENTS])


def warm_exec_git(tmp: str) -> bool:
    """The git calls of an exec job (bare cache, bundle verify and import, update-ref, checkout, clean) on a
    throwaway repository, and the files git reads for an https fetch. No network and no real repository."""
    git = ["git", "-c", "user.name=warmup", "-c", "user.email=warmup@localhost"]
    src, cache, tree = (os.path.join(tmp, name) for name in ("src", "cache.git", "exec-tree"))
    bundle = os.path.join(tmp, "job.bundle")
    run(["git", "init", "-q", src])
    run(git + ["-C", src, "commit", "-q", "--allow-empty", "-m", "warmup"])
    run(git + ["-C", src, "branch", "-f", "ns-warm"])
    run(["git", "init", "--bare", "--quiet", cache])
    run(["git", "remote", "add", "upstream", "https://github.com/warmup/warmup"], cwd=cache)
    run(["git", "config", "remote.upstream.followRemoteHEAD", "always"], cwd=cache)
    run(["git", "remote"], cwd=cache)
    run(["git", "-C", src, "bundle", "create", "-q", bundle, "ns-warm"])
    run(["git", "bundle", "verify", bundle], cwd=cache)
    run(["git", "fetch", "--quiet", bundle, "+ns-warm:refs/ns/jobs/warm"], cwd=cache)
    run(["git", "rev-parse", "refs/ns/jobs/warm"], cwd=cache)
    run(["git", "cat-file", "-e", "refs/ns/jobs/warm^{commit}"], cwd=cache)
    run(["git", "update-ref", "refs/ns/jobs/warm2", "refs/ns/jobs/warm"], cwd=cache)
    run(git + ["worktree", "add", "-q", "--detach", "--force", tree, "refs/ns/jobs/warm"], cwd=cache)
    run(["git", "checkout", "--quiet", "--force", "--detach", "refs/ns/jobs/warm"], cwd=tree)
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
    name = f"ns-warmup-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    ok = run(["tmux", "new-session", "-d", "-s", name, "sleep", "1"])
    run(["tmux", "kill-session", "-t", name])
    return ok


def warm_tool(name: str, *args: str) -> bool:
    """Read a tool's binary and run it once; a tool that is not installed is a failed (skipped) step."""
    found = shutil.which(name)
    if not found:
        return False
    read_file(os.path.realpath(found))
    return run([found, *args]) if args else True


def warm_guard() -> bool:
    """Read the guard hook and run it once with a harmless hook JSON (the result is ignored)."""
    if not os.path.exists(GUARD_HOOK):
        return False
    read_file(GUARD_HOOK)
    run(["bash", GUARD_HOOK], stdin_text=GUARD_JSON)
    return True


def warm_playwright() -> bool:
    for name in ("playwright-cli", "playwright"):
        if shutil.which(name):
            return warm_tool(name, "--version")
    return True  # not installed here: nothing to warm


def find_chromium() -> str:
    """The playwright chromium executable, or "" when no browser is installed."""
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""), os.path.expanduser("~/.cache/ms-playwright")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for entry in sorted(os.listdir(root)):
            if not entry.startswith("chromium"):
                continue
            for dirpath, _dirs, files in os.walk(os.path.join(root, entry)):
                for file_name in files:
                    if file_name in ("chrome", "headless_shell", "chrome.exe"):
                        return os.path.join(dirpath, file_name)
    return ""


def warm_chromium() -> bool:
    """Read the playwright chromium tree, then run the browser once headless on about:blank. The first browser
    use of a fresh VM takes 46 to 49 s, later ones about 1 s. Never runs past the warm-up deadline."""
    binary = find_chromium()
    if not binary:
        return False  # not installed: nothing to warm
    # Read the tree that holds the binary (its folder: libraries, snapshots, locales), stopping at the deadline.
    for dirpath, _dirs, files in os.walk(os.path.dirname(binary)):
        for file_name in files:
            if remaining() <= 0:
                return False
            try:
                read_file(os.path.join(dirpath, file_name))
            except OSError:
                pass
    return run_chromium(binary)


def run_chromium(binary: str) -> bool:
    """One headless run in its own session with a throwaway profile. The whole process group is killed after the
    run (zygote, gpu and utility helpers outlive a killed parent) and the profile folder is removed."""
    if remaining() <= 0:
        return False
    profile = tempfile.mkdtemp(prefix="ns-chromium-")
    args = [binary, "--headless", "--no-sandbox", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
            f"--user-data-dir={profile}", "--dump-dom", "about:blank"]
    proc = None
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # nosec B603
                                stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            return proc.wait(timeout=max(0.1, min(STEP_SECONDS, remaining()))) == 0
        except subprocess.TimeoutExpired:
            return False
    finally:
        if proc is not None:
            kill_group(proc)
        shutil.rmtree(profile, ignore_errors=True)


def kill_group(proc) -> None:
    """SIGKILL the process group the child leads (it called setsid), then reap the child."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        pass
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def warm_node_tools() -> bool:
    """node, npx cdk --version and tsc --version, each only if present; one that fails is skipped."""
    ok = False
    for args in (["node", "--version"], ["npx", "--no-install", "cdk", "--version"], ["tsc", "--version"]):
        if remaining() <= 0:
            break
        if shutil.which(args[0]):
            ok = run(args, strict=True) or ok
    return ok


def warm_git_steps(tmp: str) -> None:
    """The git repository steps share one worker and run one after the other, each in its own folder."""
    for name, fn in (("job-start", warm_job_start), ("cold-git", warm_exec_git)):
        folder = os.path.join(tmp, name)
        try:
            os.makedirs(folder)
        except OSError:
            pass
        step(name, lambda fn=fn, folder=folder: fn(folder))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ns-warmup-") as tmp:
        # The biggest cold reads go first so they start at once; every task shares the one deadline.
        steps = [
            ("claude", warm_claude),
            ("kiro-cli", lambda: run(["kiro-cli", "--version"])),
            ("git", None),
            ("python3.10", lambda: warm_python("3.10")),
            ("node", lambda: run(["node", "--version"])),
            ("cold-boto", warm_boto_clients),
            ("python3.12", lambda: warm_python("3.12")),
            ("aws", lambda: warm_tool("aws", "--version")),
            ("jq", lambda: warm_tool("jq", "--version")),
            ("guard-hook", warm_guard),
            ("playwright", warm_playwright),
            ("cold-dirs", warm_cold_dirs),
            ("tmux", warm_tmux),
            # Last, so they take whatever budget is left and never delay the steps above.
            ("chromium", warm_chromium),
            ("node-tools", warm_node_tools),
        ]
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for name, fn in steps:
                if fn is None:  # the two git steps log their own names
                    pool.submit(warm_git_steps, tmp)
                else:
                    pool.submit(step, name, fn)
    print(f"[warmup] done {BUDGET_SECONDS - remaining():.1f}s", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
