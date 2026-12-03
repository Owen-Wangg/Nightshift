"""The kr exec snapshot filter and the kr-remote safety-branch filter share one name list and token patterns."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_durable_results import load_kr_remote

from kiro_remote import gitlocal

KIRO = Path(__file__).resolve().parents[2] / "kiro"
HELPER = KIRO / "git-credential-tokenvault"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="kr-remote runs only on Linux (fcntl)")

# Fakes are built at run time so no literal looks like a real token to a scanner.
TOKENS = {
    "slack-bot": b"xox" + b"b-1234567890-abcdefghijkl",
    "slack-user": b"xox" + b"p-1234567890-abcdefghijkl",
    "stripe": b"sk_" + b"live_" + b"a1B2c3D4e5F6g7H8i9J0",
    "google": b"AI" + b"za" + b"A" * 35,
    "gitlab": b"glp" + b"at-" + b"a1B2c3D4e5F6g7H8i9J0",
    "aws": b"AKIA" + b"ABCDEFGHIJKLMNOP",
    "pem": b"-----BEGIN RSA PRIVATE" + b" KEY-----",
}
NAMES = [".npmrc", ".pypirc", ".git-credentials", ".netrc", "kubeconfig", ".dev.vars", "prod.tfstate", "a.tfvars",
         ".my.cnf", "vault.kdbx", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".env", "x.pem", "k.key",
         "terraform.tfstate.backup", "secrets.json", "credentials", ".htpasswd"]
OK_NAMES = ["readme.md", ".env.example", "id_rsa.pub", "main.py", "credentials.ts", "credentials_service.py"]


@pytest.fixture(name="kr_remote")
def _kr_remote(tmp_path, monkeypatch):
    return load_kr_remote(tmp_path, monkeypatch)


def _local_name(name: str) -> bool:
    return bool(gitlocal._SECRET_NAME.match(name) and not gitlocal._SECRET_OK.match(name))


def _remote_name(kr_remote, name: str, tmp_path: Path) -> bool:
    return kr_remote.safety_skip_reason(name, tmp_path) == "looks like a secret"


def test_token_pattern_lists_are_identical(kr_remote):
    assert tuple(kr_remote.SAFETY_TOKEN_PATTERNS) == tuple(gitlocal.SECRET_TOKEN_PATTERNS)


def test_every_remote_glob_is_a_local_secret_name(kr_remote):
    # Instantiate each glob: "*" becomes "x" and "?" becomes "-". The local regex must agree.
    for glob in kr_remote.SAFETY_SKIP_NAMES:
        sample = glob.replace("*", "x").replace("?", "-")
        assert _local_name(sample), f"kr-remote skips {glob!r} but gitlocal would send {sample!r}"


@pytest.mark.parametrize("name", NAMES)
def test_required_names_are_skipped_by_both(kr_remote, tmp_path, name):
    assert _local_name(name)
    assert _remote_name(kr_remote, name, tmp_path)


@pytest.mark.parametrize("name", OK_NAMES)
def test_ordinary_names_are_kept_by_both(kr_remote, tmp_path, name):
    (tmp_path / name).write_text("x\n")
    assert not _local_name(name)
    assert kr_remote.safety_skip_reason(name, tmp_path) == ""


@pytest.mark.parametrize("kind", sorted(TOKENS))
def test_both_filters_flag_every_token_family(kr_remote, tmp_path, kind):
    (tmp_path / "notes.txt").write_bytes(b"key = " + TOKENS[kind] + b"\n")
    assert gitlocal._has_secret_content(tmp_path / "notes.txt")
    assert kr_remote.safety_skip_reason("notes.txt", tmp_path) == "looks like a secret"


def test_the_secret_directories_agree(kr_remote, tmp_path):
    for directory in gitlocal._SECRET_DIRS:
        assert kr_remote.safety_skip_reason(f"{directory}/anything", tmp_path) == "looks like a secret"


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    env = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*env, "init", "-q"], cwd=root, check=True)
    (root / "c.py").write_text("x = 1\n")
    subprocess.run([*env, "add", "."], cwd=root, check=True)
    subprocess.run([*env, "commit", "-qm", "init"], cwd=root, check=True)
    return root


def test_modified_tracked_file_with_a_token_is_warned_about_and_still_sent(tmp_path, capsys):
    root = _repo(tmp_path)
    (root / "c.py").write_bytes(b"k = '" + TOKENS["slack-bot"] + b"'\n")
    bundle = gitlocal.snapshot_bundle(root)
    assert "tracked file c.py contains" in capsys.readouterr().err
    assert "c.py" not in bundle.skipped  # dropped would become a deletion on the runtime
    tree = subprocess.run(["git", "show", f"{bundle.commit}:c.py"], cwd=root, capture_output=True, check=True)
    assert TOKENS["slack-bot"] in tree.stdout


def test_modified_tracked_file_without_a_token_is_not_warned_about(tmp_path, capsys):
    root = _repo(tmp_path)
    (root / "c.py").write_text("x = 2\n")
    gitlocal.snapshot_bundle(root)
    assert "tracked file" not in capsys.readouterr().err


def _helper_python_block() -> str:
    text = HELPER.read_text(encoding="utf-8")
    return re.search(r"<<'PY'\n(.*?)\nPY\n", text, re.DOTALL).group(1)


def _run_helper_block(tmp_path: Path, api_key: str):
    fake = tmp_path / "fake"
    (fake / "botocore").mkdir(parents=True)
    (fake / "botocore" / "__init__.py").write_text("")
    (fake / "botocore" / "config.py").write_text("class Config:\n    def __init__(self, **kw): pass\n")
    (fake / "boto3.py").write_text(
        "class _C:\n"
        "    def get_workload_access_token(self, **kw): return {'workloadAccessToken': 'w'}\n"
        f"    def get_resource_api_key(self, **kw): return {{'apiKey': {api_key!r}}}\n"
        "def client(*a, **kw): return _C()\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(fake), "TV_REGION": "r", "TV_WORKLOAD": "w", "TV_PROVIDER": "p"}
    return subprocess.run([sys.executable, "-s", "-"], input=_helper_python_block(), capture_output=True,
                          text=True, env=env, check=False)


def test_helper_drops_a_trailing_newline_from_the_token(tmp_path):
    fake_token = "ghp_" + "a" * 36
    result = _run_helper_block(tmp_path, fake_token + "\n")
    assert (result.returncode, result.stdout) == (0, fake_token)


@pytest.mark.parametrize("suffix", ["\nurl=https://evil.example", " x", "\tx"])
def test_helper_rejects_a_token_with_extra_lines_or_spaces_without_echoing_it(tmp_path, suffix):
    fake_token = "ghp_" + "b" * 36
    result = _run_helper_block(tmp_path, fake_token + suffix + "\n")
    assert result.returncode == 1
    assert result.stdout == ""
    assert fake_token not in result.stderr and "evil" not in result.stderr
    assert "invalid characters" in result.stderr
