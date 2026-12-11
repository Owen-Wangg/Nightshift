"""The AgentCore build warmup hook: POST /warmup in kiro/healthcheck.py and kiro/warmup.py."""

import importlib.util
import json
import sys
import threading
import time
import types
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
TEMPLATE = Path(__file__).resolve().parents[1] / "src" / "kiro_remote" / "templates" / "developer.yaml"
HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Warmup-Type"

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="runs in the Linux image")


def _load(name):
    spec = importlib.util.spec_from_file_location(f"kr_{name}", KIRO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server(tmp_path):
    hc = _load("healthcheck")
    hc.MARKER_DIR = str(tmp_path / "markers")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), hc.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield hc, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _post(url, kind=None, timeout=10):
    request = urllib.request.Request(url, data=b"", method="POST", headers={HEADER: kind} if kind else {})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        return types.SimpleNamespace(status=response.status, body=response.read())


def _get_json(url):
    with urllib.request.urlopen(url, timeout=5) as response:  # nosec B310
        return json.loads(response.read())


def test_memory_and_unknown_types_do_nothing_and_return_200(server, monkeypatch):
    hc, url = server
    calls = []
    monkeypatch.setattr(hc.subprocess, "run", lambda *a, **k: calls.append(a))
    for kind in ("memory", "MEMORY", "bogus", None):
        assert _post(url + "/warmup", kind).status == 200
    assert calls == []


def test_disk_type_runs_the_script_and_returns_200_even_when_it_fails(server, monkeypatch):
    hc, url = server
    calls = []

    def fail(args, **kwargs):
        calls.append(args)
        raise OSError("no python")

    monkeypatch.setattr(hc.subprocess, "run", fail)
    assert _post(url + "/warmup", "disk").status == 200
    assert len(calls) == 1 and calls[0][-1].endswith("warmup.py")


def test_timeout_of_the_script_still_returns_200(server, monkeypatch):
    hc, url = server

    def hang(args, **kwargs):
        raise hc.subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(hc.subprocess, "run", hang)
    assert _post(url + "/warmup", "disk").status == 200


def test_existing_routes_are_unchanged(server):
    _, url = server
    assert _get_json(url + "/ping")["status"] in ("Healthy", "HealthyBusy")
    assert "message" in json.loads(_post(url + "/invocations").body)
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(url + "/warmup", timeout=5)  # GET is not the hook  # nosec B310
    error.value.close()
    assert error.value.code == 404


def test_ping_answers_while_warmup_runs(server, monkeypatch):
    hc, url = server
    started, release = threading.Event(), threading.Event()

    def slow(args, **kwargs):
        started.set()
        release.wait(20)

    monkeypatch.setattr(hc.subprocess, "run", slow)
    result = {}
    thread = threading.Thread(target=lambda: result.update(status=_post(url + "/warmup", "disk", 30).status))
    thread.start()
    assert started.wait(10)
    begin = time.monotonic()
    assert _get_json(url + "/ping")["status"]
    assert time.monotonic() - begin < 2
    release.set()
    thread.join(10)
    assert result == {"status": 200}


def test_warmup_script_logs_steps_and_always_exits_zero(monkeypatch, capsys):
    wu = _load("warmup")
    monkeypatch.setattr(wu.shutil, "which", lambda name: None)
    monkeypatch.setattr(wu, "KR_PYTHON", "/nonexistent/python")
    monkeypatch.setattr(wu, "KR_REMOTE", "/nonexistent/kr-remote")
    assert wu.main() == 0
    err = capsys.readouterr().err
    for name in ("claude", "job-start", "cold-dirs", "cold-boto", "cold-git", "python3.12", "python3.10", "tmux", "node", "kiro-cli"):
        assert f"[warmup] {name} " in err
    assert "[warmup] done" in err


def test_warmup_script_stops_when_the_budget_is_used_up(monkeypatch, capsys):
    wu = _load("warmup")
    monkeypatch.setattr(wu, "_deadline", time.monotonic() - 1)
    ran = []
    wu.step("late", lambda: ran.append(1))
    assert ran == [] and "late" in capsys.readouterr().err


def test_warmup_step_exception_does_not_propagate(capsys):
    wu = _load("warmup")

    def boom():
        raise RuntimeError("x")

    wu.step("boom", boom)
    wu.step("after", lambda: True)
    err = capsys.readouterr().err
    assert "boom" in err and "failed: RuntimeError" in err and "after" in err and "ok" in err


def test_warmup_command_timeout_is_capped_by_the_budget(monkeypatch):
    wu = _load("warmup")
    seen = []
    monkeypatch.setattr(wu.shutil, "which", lambda name: "/bin/true")
    monkeypatch.setattr(wu.subprocess, "run", lambda args, **k: seen.append(k["timeout"]) or type("R", (), {"returncode": 0})())
    monkeypatch.setattr(wu, "_deadline", time.monotonic() + 5)
    assert wu.run(["x"]) is True
    assert seen[0] <= 5


def test_template_declares_the_warmup_hook_on_the_serving_port():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "HooksConfiguration:" in text and "HttpPost:" in text
    assert "Path: /warmup" in text and "Port: 8080" in text
    assert "KR_HEALTH_PORT" not in text and '"8080"' in (KIRO / "healthcheck.py").read_text()


def test_image_carries_the_warmup_script():
    assert "COPY --chown=root:root --chmod=0644 warmup.py /app/warmup.py" in (KIRO / "Dockerfile").read_text()
    assert "!warmup.py" in (KIRO / ".dockerignore").read_text().splitlines()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from kiro_remote import provisioning
    assert "warmup.py" in provisioning._IMAGE_INCLUDE
