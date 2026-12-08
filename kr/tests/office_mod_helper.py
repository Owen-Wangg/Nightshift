"""Shared check for the office module stubs: the file is served by kr office and registers itself under its name."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import urllib.request
from importlib import resources

import pytest
from test_office import BUCKET, DEV, StubS3

from kiro_remote import office

STATIC = resources.files("kiro_remote").joinpath("office_static")


def check_module_is_served_and_registers(name: str) -> None:
    """Serve m-NAME.js through a real kr office server, then run it against a fake krOffice and read what it registered."""
    srv = office.make_server(StubS3(), BUCKET, DEV, port=0, token="tok")
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        with urllib.request.urlopen(f"{base}/static/m-{name}.js", timeout=10) as reply:
            assert reply.status == 200 and "javascript" in reply.headers["Content-Type"]
            source = reply.read().decode("utf-8")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)
    html = STATIC.joinpath("index.html").read_text(encoding="utf-8")
    assert len(re.findall(rf'src="/static/m-{name}\.js"', html)) == 1  # listed once, with the nonce
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ("const seen = []; global.krOffice = { register: m => { seen.push(m); return true; } };"
              "eval(require('fs').readFileSync(0, 'utf8'));"
              "console.log(JSON.stringify(seen.map(m => ({ name: m.name, init: typeof m.init }))));")
    done = subprocess.run([node, "-e", script], input=source, check=False, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [{"name": name, "init": "function"}]
