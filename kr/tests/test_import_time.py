"""Start-up cost: kr --help and importing the CLI must not load boto3 or the AgentCore SDK."""

from __future__ import annotations

import subprocess
import sys
import types

CHECK = """
import sys
{body}
bad = [m for m in ("boto3", "botocore", "bedrock_agentcore") if m in sys.modules]
print("LOADED:" + ",".join(bad))
"""


def run(body: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", CHECK.format(body=body)], check=False, capture_output=True, text=True,
                          timeout=120)


def test_importing_cli_does_not_load_boto3():
    done = run("import kiro_remote.cli, kiro_remote.aws, kiro_remote.remote, kiro_remote.provisioning")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "LOADED:"


def test_help_does_not_load_boto3():
    done = run("""
from kiro_remote.cli import main
try:
    main(["--help"])
except SystemExit as stop:
    assert stop.code == 0
""")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().endswith("LOADED:")


def test_client_config_is_built_lazily_and_once():
    done = run("""
import kiro_remote.aws as aws
assert "botocore" not in sys.modules
assert aws.CLIENT_CONFIG is aws.client_config()
assert aws.CLIENT_CONFIG.connect_timeout == 5
""")
    assert done.returncode == 0, done.stderr


def test_http_client_is_reused():
    from kiro_remote import remote

    made = []

    class Session:
        def client(self, name, config=None):
            made.append(name)
            return types.SimpleNamespace(name=name)

    box = remote.Remote(Session(), "arn", "sid")
    assert box._http_client() is box._http_client()
    assert made == ["bedrock-agentcore"]
    assert remote.Remote(Session(), "arn", "sid")._http_client() is not box._http_client()


def test_no_background_thread_imports_the_shell_sdk():
    from kiro_remote import remote

    assert not hasattr(remote, "prefetch_shell")  # a racing import of boto3 broke a shell test
