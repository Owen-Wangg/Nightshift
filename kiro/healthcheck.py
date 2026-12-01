"""Minimal HTTP server for the AgentCore Runtime /ping health check.

Reports "HealthyBusy" while a detached job (see job.sh) is running, so the
session stays alive past the idle timeout, and "Healthy" otherwise so idle
sessions are cleaned up.

time_of_last_update changes only when the status changes. Setting it to the
current time on every ping would stop the idle timeout from ever firing.
https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-long-run.html
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import os
import subprocess
import threading
import time

MARKER_DIR = "/tmp/agent-jobs"

_lock = threading.Lock()
_state = {"status": "Healthy", "changed_at": int(time.time())}


def _job_running() -> bool:
    """True if any job marker has a live tmux session (ignores stale markers)."""
    try:
        job_ids = os.listdir(MARKER_DIR)
    except FileNotFoundError:
        return False
    for job_id in job_ids:
        result = subprocess.run(["tmux", "has-session", "-t", job_id], capture_output=True)
        if result.returncode == 0:
            return True
    return False


def current_status() -> dict:
    status = "HealthyBusy" if _job_running() else "Healthy"
    with _lock:
        if status != _state["status"]:
            _state["status"] = status
            _state["changed_at"] = int(time.time())
        return {"status": _state["status"], "time_of_last_update": _state["changed_at"]}


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, body: dict):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.path == "/ping":
            self._send_json(current_status())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/invocations":
            self._send_json({"message": "Use WebSocket PTY or InvokeAgentRuntimeCommand to interact with Kiro"})
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    print("Health check server on :8080 - interact via WebSocket PTY or InvokeAgentRuntimeCommand")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
