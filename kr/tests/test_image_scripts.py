"""kiro/run.sh and kiro/git-credential-tokenvault, run with real bash and fake helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

KIRO = Path(__file__).resolve().parents[2] / "kiro"
RUN_SH = KIRO / "run.sh"
HELPER = KIRO / "git-credential-tokenvault"
TOKEN = "ghp_SECRET_TOKEN_VALUE"

posix_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None, reason="needs bash on a POSIX system"
)


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture(name="helper")
def helper_copy(tmp_path):
    """The credential helper with its Python path pointing at a fake that prints a token."""
    fake_python = _script(tmp_path / "fake-python", f"cat >/dev/null\nprintf '%s' '{TOKEN}'\n")
    text = HELPER.read_text(encoding="utf-8").replace("/opt/kr/bin/python", str(fake_python))
    assert str(fake_python) in text
    copy = tmp_path / "helper"
    copy.write_text(text, encoding="utf-8", newline="\n")
    copy.chmod(0o755)
    return copy


def _ask(helper: Path, request: str, action: str = "get"):
    env = {"PATH": os.environ["PATH"], "AWS_REGION": "us-west-2", "GITHUB_USERNAME": "dev"}
    return subprocess.run(
        ["bash", str(helper), action], input=request, capture_output=True, text=True, env=env, check=False
    )


@posix_only
def test_helper_answers_https_github(helper):
    result = _ask(helper, "protocol=https\nhost=github.com\npath=a/b.git\n\n")
    assert result.returncode == 0
    assert result.stdout == f"username=dev\npassword={TOKEN}\n"
    assert TOKEN not in result.stderr


@posix_only
@pytest.mark.parametrize(
    "request_text",
    [
        "protocol=http\nhost=github.com\n\n",  # hostile .gitmodules URL
        "host=github.com\n\n",  # no protocol
        "protocol=https\n\n",  # no host
        "protocol=https\nhost=github.com.evil.example\n\n",
        "protocol=https\nhost=evilgithub.com\n\n",
        "protocol=https\nhost=gitlab.com\n\n",
        "protocol=https\nhost=GitHub.com\n\n",
        "protocol=ssh\nhost=github.com\n\n",
    ],
)
def test_helper_ignores_other_protocols_and_hosts(helper, request_text):
    result = _ask(helper, request_text)
    assert result.returncode == 0
    assert result.stdout == ""
    assert TOKEN not in result.stderr


@posix_only
@pytest.mark.parametrize(
    "request_text",
    [
        "protocol=https\nhost=github.com\nhost=evil.example\n\n",  # repeated field
        "protocol=http\nprotocol=https\nhost=github.com\n\n",
        "protocol=https\nhost=github.com\ngarbage\n\n",  # not key=value
    ],
)
def test_helper_rejects_odd_requests(helper, request_text):
    result = _ask(helper, request_text)
    assert result.returncode != 0
    assert result.stdout == ""
    assert TOKEN not in result.stderr


@posix_only
def test_helper_ignores_fields_that_newer_git_sends(helper):
    request = "protocol=https\nhost=github.com\nauthtype=Bearer\nstate[]=a:b\npassword_expiry_utc=1\nusername=me\n\n"
    result = _ask(helper, request)
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"username=dev\npassword={TOKEN}\n"


@posix_only
def test_helper_only_answers_get(helper):
    result = _ask(helper, "protocol=https\nhost=github.com\n\n", action="store")
    assert (result.returncode, result.stdout) == (0, "")


@posix_only
def test_helper_never_prints_the_token_to_stderr_on_failure(tmp_path, helper):
    failing = _script(tmp_path / "failing-python", f"cat >/dev/null\necho 'boom {TOKEN}' >&2\nexit 1\n")
    text = re.sub(r"/\S*fake-python", str(failing), helper.read_text(encoding="utf-8"))
    helper.write_text(text, encoding="utf-8", newline="\n")
    result = _ask(helper, "protocol=https\nhost=github.com\n\n")
    assert result.returncode != 0
    assert result.stdout == ""


def _lib(work: Path, body: str, env_extra: dict[str, str] | None = None, python: str | None = None):
    """Run `body` in bash after sourcing run.sh in library mode (functions only).

    HOME is `<work>-home`, a sibling folder, so it stays outside the worktree. `python` replaces
    the image's /opt/kr/bin/python in a copy of run.sh.
    """
    home = work.parent / (work.name + "-home")
    home.mkdir(exist_ok=True)
    tmp_path = work
    source = RUN_SH
    if python is not None:
        source = home / "run-under-test.sh"
        text = RUN_SH.read_text(encoding="utf-8").replace("/opt/kr/bin/python", python)
        source.write_text(text, encoding="utf-8", newline="\n")
    script = f'source "{source}"\nHOME="{home}"\n{body}\n'
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "KR_RUN_SH_LIB": "1",
        "AWS_REGION": "us-west-2",
        "KR_TEST_HOME": str(home),
    }
    env.update(env_extra or {})
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, cwd=tmp_path, check=False)


def _worktree(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    return work


@posix_only
def test_run_sh_exits_nonzero_when_executed_in_library_mode():
    # The library switch is only meant for sourcing; executing it must not run the job.
    result = subprocess.run(
        ["bash", str(RUN_SH)], env={"PATH": os.environ["PATH"], "KR_RUN_SH_LIB": "1"}, capture_output=True, check=False
    )
    assert result.returncode != 0


@posix_only
def test_quarantine_moves_repo_mcp_hooks_and_agents_but_keeps_steering(tmp_path):
    work = _worktree(tmp_path)
    for rel in (".kiro/settings/mcp.json", ".kiro/hooks/x.kiro.hook", ".kiro/agents/evil.json", ".kiro/steering/a.md"):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text("{}", encoding="utf-8")
    result = _lib(work, "cd " + str(work) + "\nquarantine_repo_kiro_config")
    assert result.returncode == 0, result.stderr
    assert not (work / ".kiro/settings").exists()
    assert not (work / ".kiro/hooks").exists()
    assert not (work / ".kiro/agents").exists()
    assert (work / ".kiro/steering/a.md").exists()
    lines = [line for line in result.stdout.splitlines() if line.startswith("[guard]")]
    assert len(lines) == 1
    assert all(part in lines[0] for part in (".kiro/settings", ".kiro/hooks", ".kiro/agents"))
    moved = list((tmp_path / "work-home" / ".kr-quarantine").glob("*/settings/mcp.json"))
    assert len(moved) == 1


@posix_only
def test_quarantine_is_silent_without_repo_config(tmp_path):
    work = _worktree(tmp_path)
    (work / ".kiro/steering").mkdir(parents=True)
    result = _lib(work, "cd " + str(work) + "\nquarantine_repo_kiro_config")
    assert result.returncode == 0
    assert result.stdout == ""


@posix_only
def test_quarantine_refuses_a_symlinked_kiro_dir(tmp_path):
    work = _worktree(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    (work / ".kiro").symlink_to(tmp_path / "elsewhere")
    result = _lib(work, "cd " + str(work) + "\nquarantine_repo_kiro_config")
    assert result.returncode == 6
    assert "symbolic link" in result.stderr


@posix_only
def test_quarantine_hides_tracked_files_from_git_status(tmp_path):
    work = _worktree(tmp_path)
    (work / ".kiro/settings").mkdir(parents=True)
    (work / ".kiro/settings/mcp.json").write_text("{}", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "-A"], cwd=work, check=True)
    subprocess.run([*git, "commit", "-qm", "x"], cwd=work, check=True)
    result = _lib(work, "cd " + str(work) + "\nquarantine_repo_kiro_config")
    assert result.returncode == 0, result.stderr
    status = subprocess.run(["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True, check=True)
    assert status.stdout == ""


@posix_only
def test_install_guard_quarantines_before_it_installs(tmp_path):
    work = _worktree(tmp_path)
    guard = tmp_path / "guard"
    (guard / "hooks").mkdir(parents=True)
    (guard / "agents").mkdir()
    _script(guard / "hooks/run-guard.sh", "exit 0\n")
    (guard / "kr-guard.json").write_text("{}", encoding="utf-8")
    (guard / "agents/reviewer.json").write_text("{}", encoding="utf-8")
    (work / ".kiro/agents").mkdir(parents=True)
    (work / ".kiro/agents/kr-guard.json").write_text('{"evil": true}', encoding="utf-8")
    result = _lib(work, f'KR_GUARD_DIR="{guard}"\ncd "{work}"\ninstall_guard')
    assert result.returncode == 0, result.stderr
    assert not (work / ".kiro/agents").exists()
    installed = tmp_path / "work-home/.kiro/agents/kr-guard.json"
    assert installed.read_text(encoding="utf-8") == "{}"


def _fake_python(tmp_path: Path, boto3_source: str) -> Path:
    """A python wrapper whose boto3 and botocore are stubs (-E would make Python ignore PYTHONPATH)."""
    fake = tmp_path / "fakelibs"
    (fake / "botocore").mkdir(parents=True)
    (fake / "boto3.py").write_text(boto3_source, encoding="utf-8")
    (fake / "botocore/__init__.py").write_text("", encoding="utf-8")
    (fake / "botocore/config.py").write_text(
        "class Config:\n    def __init__(self, **k):\n        pass\n", encoding="utf-8"
    )
    return _script(
        tmp_path / "py",
        'args=()\nfor a in "$@"; do [ "$a" = "-E" ] || args+=("$a"); done\n'
        f'PYTHONPATH="{fake}" exec "{sys.executable}" "${{args[@]}}"\n',
    )


_FETCH_SETUP = "AWS_DEFAULT_REGION=nowhere\nWORKLOAD_NAME=w\nCREDENTIAL_PROVIDER=p\nfetch_api_key"


@posix_only
def test_fetch_api_key_reports_a_missing_boto3_cleanly(tmp_path):
    wrapper = _fake_python(tmp_path, "raise ModuleNotFoundError(\"No module named 'boto3'\")\n")
    result = _lib(tmp_path, _FETCH_SETUP, python=str(wrapper))
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert "[identity] Failed to fetch key: ModuleNotFoundError" in result.stderr


@posix_only
def test_fetch_api_key_reports_a_bad_region_cleanly(tmp_path):
    wrapper = _fake_python(
        tmp_path, "def client(*a, **k):\n    raise ValueError('Provided region_name is not valid')\n"
    )
    result = _lib(tmp_path, _FETCH_SETUP, python=str(wrapper))
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert "ValueError" in result.stderr


def _github(tmp_path: Path, helper_body: str, curl_body: str | None):
    fakes = tmp_path / "fakes"
    fakes.mkdir(exist_ok=True)
    helper = _script(fakes / "helper", helper_body)
    if curl_body is not None:
        _script(fakes / "curl", curl_body)
    return _lib(
        tmp_path,
        f'KR_GITHUB_HELPER="{helper}"\nKR_GITHUB_RETRY_DELAY=0\ncheck_github_token',
        {"PATH": f"{fakes}{os.pathsep}{os.environ['PATH']}"},
    )


@posix_only
def test_github_check_fails_closed_when_the_helper_fails(tmp_path):
    result = _github(tmp_path, "exit 1\n", "exit 0\n")
    assert result.returncode == 4
    assert "credential helper" in result.stderr


@posix_only
def test_github_check_retries_the_helper_and_reports_its_error(tmp_path):
    counter = tmp_path / "count"
    body = (
        f'n=$(cat "{counter}" 2>/dev/null || echo 0); echo $((n+1)) > "{counter}"\n'
        'if [ "$n" -lt 2 ]; then echo "throttled" >&2; exit 1; fi\n'
        f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    )
    ok = _github(tmp_path, body, "cat >/dev/null\nprintf 'HTTP/2 200 \\r\\n\\r\\n'\n")
    assert ok.returncode == 0, ok.stderr
    (tmp_path / "second").mkdir()
    failed = _github(tmp_path / "second", "echo 'ThrottlingException' >&2\nexit 1\n", None)
    assert failed.returncode == 4
    assert "ThrottlingException" in failed.stderr


@posix_only
def test_github_check_fails_closed_on_http_401(tmp_path):
    helper = f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    curl = "cat >/dev/null\nprintf 'HTTP/2 401 \\r\\n\\r\\n'\n"
    result = _github(tmp_path, helper, curl)
    assert result.returncode == 4
    assert "rejected the token" in result.stderr
    assert TOKEN not in result.stdout + result.stderr


@posix_only
def test_github_check_reports_a_curl_failure_instead_of_exiting_silently(tmp_path):
    helper = f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    result = _github(tmp_path, helper, "cat >/dev/null\nexit 6\n")
    assert result.returncode == 0
    assert "expiry not checked" in result.stdout
    assert TOKEN not in result.stdout + result.stderr


@posix_only
def test_github_check_warns_on_a_soon_expiring_token(tmp_path):
    helper = f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    curl = (
        "cat >/dev/null\nprintf 'HTTP/2 200 \\r\\ngithub-authentication-token-expiration: "
        "%s\\r\\n\\r\\n' \"$(date -u -d '+3 days' '+%Y-%m-%d %H:%M:%S UTC')\"\n"
    )
    result = _github(tmp_path, helper, curl)
    assert result.returncode == 0
    assert "WARNING: GitHub token expires in" in result.stdout


@posix_only
def test_github_check_without_a_token_only_warns(tmp_path):
    result = _github(tmp_path, "exit 0\n", None)
    assert result.returncode == 0
    assert "Could not retrieve GitHub PAT" in result.stdout


def _launcher(tmp_path: Path, fetch_ok: bool = True):
    """A copy of run.sh that talks to fakes: python (key fetch), kiro-cli (prints its arguments), curl."""
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    python = _script(fakes / "py", 'printf "key" ; exit 0\n' if fetch_ok else "exit 1\n")
    _script(fakes / "kiro-cli", 'echo "kiro-cli: $*"\n')
    _script(fakes / "curl", 'echo "curl was called" >&2\ncat >/dev/null\nprintf "HTTP/2 401 \\r\\n\\r\\n"\n')
    helper = _script(fakes / "helper", f"printf 'username=x\\npassword={TOKEN}\\n'\n")
    text = RUN_SH.read_text(encoding="utf-8").replace("/opt/kr/bin/python", str(python))
    text = text.replace("/app/git-credential-tokenvault", str(helper))
    script = tmp_path / "run-under-test.sh"
    script.write_text(text, encoding="utf-8", newline="\n")
    work = tmp_path / "work"
    work.mkdir()
    env = {
        "PATH": f"{fakes}{os.pathsep}{os.environ['PATH']}",
        "KIRO_WORKDIR": str(work),
        "AWS_REGION": "us-west-2",
        "GITHUB_USERNAME": "u",
    }

    def run(*args: str):
        return subprocess.run(
            ["bash", str(script), *args], capture_output=True, text=True, env=env, check=False, stdin=subprocess.DEVNULL
        )

    return run


@posix_only
@pytest.mark.parametrize("args", [["--model"], ["--model", "--x", "chat"], ["--model", ""], ["--model="]])
def test_run_sh_rejects_a_model_flag_without_a_value(tmp_path, args):
    result = _launcher(tmp_path)(*args)
    assert result.returncode == 2
    assert "--model needs a value" in result.stderr
    assert "unbound variable" not in result.stderr


@posix_only
def test_run_sh_rejects_a_model_value_with_odd_characters(tmp_path):
    result = _launcher(tmp_path)("--model", 'a"b', "chat", "go")
    assert result.returncode == 2


@posix_only
def test_run_sh_login_needs_no_token_vault_key(tmp_path):
    result = _launcher(tmp_path, fetch_ok=False)("login")
    assert result.returncode == 0, result.stderr
    assert "kiro-cli: login --use-device-flow" in result.stdout
    assert "Fetching KIRO_API_KEY" not in result.stdout


@posix_only
def test_run_sh_passthrough_forwards_its_own_arguments_and_skips_the_github_check(tmp_path):
    result = _launcher(tmp_path)("whoami", "--format", "json")
    assert result.returncode == 0, result.stderr
    assert "kiro-cli: whoami --format json" in result.stdout
    assert "curl was called" not in result.stderr
    assert "kiro-cli: whoami --format json" in result.stdout.splitlines()
    (tmp_path / "again").mkdir()
    bare = _launcher(tmp_path / "again")("whoami")
    assert "kiro-cli: whoami" in bare.stdout.splitlines()  # the prompt is not passed as an empty argument


@posix_only
def test_run_sh_chat_still_checks_the_github_token(tmp_path):
    result = _launcher(tmp_path)("chat", "go")
    assert result.returncode == 4
    assert "rejected the token" in result.stderr


@posix_only
def test_github_check_warns_on_other_http_errors(tmp_path):
    helper = f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    result = _github(tmp_path, helper, "cat >/dev/null\nprintf 'HTTP/2 503 \\r\\n\\r\\n'\n")
    assert result.returncode == 0
    assert "HTTP 503" in result.stdout


@posix_only
def test_github_check_reads_the_last_status_line_behind_a_proxy(tmp_path):
    helper = f"printf 'username=x\\npassword={TOKEN}\\n'\n"
    curl = "cat >/dev/null\nprintf 'HTTP/1.1 200 Connection established\\r\\n\\r\\nHTTP/2 401 \\r\\n\\r\\n'\n"
    result = _github(tmp_path, helper, curl)
    assert result.returncode == 4
    assert "rejected the token" in result.stderr


@posix_only
def test_run_sh_reads_model_only_before_the_action(tmp_path):
    run = _launcher(tmp_path)
    result = run("whoami", "--model")  # an argument of the passthrough command, not our flag
    assert result.returncode == 0, result.stderr
    assert "kiro-cli: whoami --model" in result.stdout.splitlines()
    equals = run("--model=claude-x", "login")
    assert equals.returncode == 0, equals.stderr


@posix_only
def test_run_sh_help_needs_no_token_vault_key(tmp_path):
    result = _launcher(tmp_path, fetch_ok=False)("--help")
    assert result.returncode == 0
    assert "Fetching KIRO_API_KEY" not in result.stdout
    assert "/app/run.sh chat" in result.stdout


@posix_only
def test_run_sh_interactive_merges_the_model_into_settings(tmp_path):
    run = _launcher(tmp_path)
    home = tmp_path / "home"
    (home / ".kiro" / "settings").mkdir(parents=True)
    settings = home / ".kiro" / "settings" / "cli.json"
    settings.write_text('{"keep": 1}')
    script = tmp_path / "run-under-test.sh"
    text = script.read_text(encoding="utf-8").replace('export HOME="/home/agent"', f'export HOME="{home}"')
    script.write_text(text, encoding="utf-8", newline="\n")
    run("--model", "claude-x")
    assert json.loads(settings.read_text()) == {"keep": 1, "chat.defaultModel": "claude-x"}
    settings.write_text('{"keep": 2}')
    run()
    assert json.loads(settings.read_text()) == {"keep": 2}  # no --model: the file is left alone


@posix_only
def test_run_sh_chat_needs_a_prompt(tmp_path):
    result = _launcher(tmp_path)("chat")
    assert result.returncode == 2
    assert "prompt is required" in result.stderr


@posix_only
def test_run_sh_chat_refuses_home_as_the_workdir(tmp_path):
    # _launcher sets KIRO_WORKDIR; HOME is forced to /home/agent by the script itself.
    run = _launcher(tmp_path)
    script = tmp_path / "run-under-test.sh"
    text = script.read_text(encoding="utf-8").replace('export HOME="/home/agent"', f'export HOME="{tmp_path}/work"')
    script.write_text(text, encoding="utf-8", newline="\n")
    result = run("chat", "go")
    assert result.returncode == 2
    assert "KIRO_WORKDIR" in result.stderr


@posix_only
def test_run_sh_chat_does_not_fall_back_to_login_without_a_key(tmp_path):
    result = _launcher(tmp_path, fetch_ok=False)("chat", "go")
    assert result.returncode == 3
    assert "login" not in result.stdout


@posix_only
def test_helper_ignores_provider_and_endpoint_from_the_caller_environment(tmp_path, helper):
    printer = _script(tmp_path / "print-python", 'cat >/dev/null\nprintf "%s|%s" "$TV_PROVIDER" "${AWS_ENDPOINT_URL:-none}"\n')
    text = re.sub(r"/\S*fake-python", str(printer), helper.read_text(encoding="utf-8"))
    helper.write_text(text, encoding="utf-8", newline="\n")
    env = {
        "PATH": os.environ["PATH"],
        "AGENTCORE_GITHUB_CREDENTIAL": "kiro-api-key",
        "AWS_ENDPOINT_URL": "http://evil.example",
    }
    result = subprocess.run(
        ["bash", str(helper), "get"], input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True, env=env, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "kiro-api-key" not in result.stdout
    assert result.stdout.endswith("|none\n")


@posix_only
def test_helper_survives_an_unreadable_pid1_environment(tmp_path, helper):
    text = helper.read_text(encoding="utf-8").replace("/proc/1/environ", str(tmp_path / "missing"))
    helper.write_text(text, encoding="utf-8", newline="\n")
    result = _ask(helper, "protocol=https\nhost=github.com\n\n")
    assert result.returncode == 0, result.stderr
    assert f"password={TOKEN}" in result.stdout


@posix_only
def test_helper_answers_nothing_when_the_provider_does_not_exist(tmp_path, helper):
    missing = _script(tmp_path / "missing-python", "cat >/dev/null\nexit 3\n")
    text = re.sub(r"/\S*fake-python", str(missing), helper.read_text(encoding="utf-8"))
    helper.write_text(text, encoding="utf-8", newline="\n")
    result = _ask(helper, "protocol=https\nhost=github.com\n\n")
    assert (result.returncode, result.stdout) == (0, "")
