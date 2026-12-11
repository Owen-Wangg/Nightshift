"""Minimal HTTP server for the AgentCore Runtime /ping health check.

Reports "HealthyBusy" while a detached job (see kr-remote) is running, so the
session stays alive past the idle timeout, and "Healthy" otherwise so idle
sessions are cleaned up.

time_of_last_update changes only when the status changes. Setting it to the
current time on every ping would stop the idle timeout from ever firing.
https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-long-run.html
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess  # nosec B404 - runs the fixed warm-up script
import sys
import threading
import time
from urllib.parse import urlsplit

MARKER_DIR = "/tmp/agent-jobs"  # nosec B108 - microVM-local job markers
PROC_DIR = "/proc"
REAP_INTERVAL_SECONDS = 5
WARMUP_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Warmup-Type"
WARMUP_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "warmup.py")
WARMUP_TIMEOUT_SECONDS = 100  # warmup.py keeps its own 90 s budget; the memory and disk calls share 120 s
MARKER_GRACE_SECONDS = 30  # a job marker is written before its _run process exists

_lock = threading.Lock()
_state = {"status": "Healthy", "changed_at": int(time.time())}


def _running_job_ids() -> set:
    """Job IDs whose `kr-remote _run <id>` process is alive.

    Reads /proc instead of asking tmux: no child process to wait for (the reaper below
    would race with it), and no way for a hung tmux server to hang /ping.
    """
    running = set()
    try:
        entries = os.listdir(PROC_DIR)
    except OSError:
        return running
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(PROC_DIR, entry, "cmdline"), "rb") as handle:
                args = handle.read().rstrip(b"\0").split(b"\0")  # cmdline ends with a NUL
        except OSError:
            continue  # the process exited while we looked
        if len(args) >= 3 and args[-3].endswith(b"kr-remote") and args[-2] == b"_run":
            running.add(args[-1].decode("utf-8", "replace"))
    return running


def _job_running() -> bool:
    """True if any job marker belongs to a live job or is younger than the grace period.

    Markers of dead jobs (a SIGKILLed _run never removes its own) are deleted here.
    """
    try:
        job_ids = os.listdir(MARKER_DIR)
    except FileNotFoundError:
        return False
    if not job_ids:
        return False
    running = _running_job_ids()
    busy = False
    for job_id in job_ids:
        if job_id in running:
            busy = True
            continue
        path = os.path.join(MARKER_DIR, job_id)
        try:
            if time.time() - os.stat(path).st_mtime < MARKER_GRACE_SECONDS:
                busy = True
            else:
                os.unlink(path)
        except OSError:
            pass  # removed meanwhile, or not deletable
    return busy


def _reap_zombies() -> None:
    """This process is PID 1 in the container, so processes whose parent exited (for example
    a tmux server) are handed to it and stay as zombies until someone waits for them."""
    while True:
        time.sleep(REAP_INTERVAL_SECONDS)
        try:
            while os.waitpid(-1, os.WNOHANG)[0] != 0:
                pass
        except OSError:
            pass  # no children right now (ChildProcessError), or an error that must not end this thread


def current_status() -> dict:
    # Decide inside the lock: pings run in parallel threads, and a slow older scan
    # must not overwrite a newer result.
    with _lock:
        status = "HealthyBusy" if _job_running() else "Healthy"
        if status != _state["status"]:
            _state["status"] = status
            _state["changed_at"] = int(time.time())
        return {"status": _state["status"], "time_of_last_update": _state["changed_at"]}


def run_warmup(kind: str) -> None:
    """Build warmup hook. "memory" (before the snapshot) does nothing, so no socket or random state is
    kept. "disk" (on a test restore) reads what jobs use so new sessions find it already loaded. Never
    raises: the hook must answer 200 even when a step fails or the budget runs out."""
    if kind != "disk":
        return
    try:
        subprocess.run([sys.executable, "-s", "-E", WARMUP_SCRIPT], stdin=subprocess.DEVNULL,  # nosec B603
                       stdout=subprocess.DEVNULL, timeout=WARMUP_TIMEOUT_SECONDS, check=False)  # stderr = the log
    except (OSError, subprocess.SubprocessError) as error:
        print(f"[warmup] script failed: {error}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # a client that sends half a request must not hold a thread forever

    def _send_json(self, body: dict):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if urlsplit(self.path).path == "/ping":
            self._send_json(current_status())
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self):
        self.send_response(200 if urlsplit(self.path).path == "/ping" else 404)
        self.end_headers()

    def do_POST(self):
        if urlsplit(self.path).path == "/invocations":
            self._send_json({"message": "Use WebSocket PTY or InvokeAgentRuntimeCommand to interact with Kiro"})
        elif urlsplit(self.path).path == "/warmup":
            # Runs in this request's own thread (ThreadingHTTPServer), so /ping stays fast meanwhile.
            run_warmup(self.headers.get(WARMUP_HEADER, "").strip().lower())
            self._send_json({"status": "ok"})
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    # AgentCore sends health checks to 0.0.0.0:8080. KR_HEALTH_PORT exists only so tests can pick a free port.
    try:
        port = int(os.environ.get("KR_HEALTH_PORT", "8080"))
        server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # nosec B104 - must listen on all interfaces
    except (ValueError, OSError) as error:
        raise SystemExit(f"Health check server cannot start: {error}")
    print(f"Health check server on :{port} - interact via WebSocket PTY or InvokeAgentRuntimeCommand")
    if os.getpid() == 1:
        threading.Thread(target=_reap_zombies, daemon=True).start()
    server.serve_forever()
