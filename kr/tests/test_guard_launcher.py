"""Launcher and image checks for the kr-guard layer (Dockerfile, run.sh, agent JSON)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from guard_pyc import guard_hooks, use_compiled_hook  # noqa: F401  (guard_hooks is the fixture)

ROOT = Path(__file__).resolve().parents[2]
KIRO = ROOT / "kiro"
DOCKERFILE = (KIRO / "Dockerfile").read_text(encoding="utf-8")
RUN_SH = (KIRO / "run.sh").read_text(encoding="utf-8")
AGENT_FILES = [KIRO / "guard" / "kr-guard.json", *sorted((KIRO / "guard" / "agents").glob("*.json"))]


def test_dockerfile_copies_guard_root_owned() -> None:
    assert re.search(r"^COPY --chown=root:root guard/ /opt/kr/guard/$", DOCKERFILE, re.MULTILINE)
    assert "chmod -R go-w" in DOCKERFILE
    assert "chmod 0755 /opt/kr/guard/hooks/run-guard.sh" in DOCKERFILE
    # Nothing may hand the guard directory to the agent user.
    assert not re.search(r"chown[^\n]*agent[^\n]*/opt/kr/guard", DOCKERFILE)


@pytest.mark.parametrize("path", AGENT_FILES, ids=lambda p: p.name)
def test_agent_hook_points_at_root_owned_script(path: Path) -> None:
    agent = json.loads(path.read_text(encoding="utf-8"))
    assert agent["name"] == path.stem
    commands = [h["action"]["command"] for h in agent["hooks"]]
    assert commands == ["bash /opt/kr/guard/hooks/run-guard.sh"]
    assert agent["tools"] == ["*"]


def test_general_task_execution_agent_is_shipped() -> None:
    assert (KIRO / "guard" / "agents" / "general-task-execution.json").is_file()


def test_run_sh_passes_agent_on_chat_and_resume() -> None:
    chat = re.search(r"^    chat\)\n(.*?)\n      ;;", RUN_SH, re.MULTILINE | re.DOTALL)
    resume = re.search(r"^    resume\)\n(.*?)\n      ;;", RUN_SH, re.MULTILINE | re.DOTALL)
    assert chat and resume
    for block in (chat.group(1), resume.group(1)):
        assert "install_guard" in block
        assert "--agent kr-guard" in block
    interactive = re.search(r"^    interactive\)\n(.*?)\n      ;;", RUN_SH, re.MULTILINE | re.DOTALL)
    assert interactive and "--agent" not in interactive.group(1)
    assert "install_guard" not in interactive.group(1)


@pytest.fixture
def launcher(tmp_path: Path) -> dict:
    """Extract install_guard from run.sh and run it against a fake guard directory."""
    if os.name == "nt":
        # run.sh only runs in the Linux image. On Windows runners `bash` is the WSL stub, which
        # fails without a Linux distribution installed.
        pytest.skip("run.sh is Linux-only")
    guard = tmp_path / "guard"
    (guard / "hooks").mkdir(parents=True)
    (guard / "agents").mkdir()
    hook = guard / "hooks" / "run-guard.sh"
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o755)
    for src in AGENT_FILES:
        dest = guard / src.relative_to(KIRO / "guard")
        shutil.copy(src, dest)
    func = re.search(r"^install_guard\(\) \{\n.*?^\}\n", RUN_SH, re.MULTILINE | re.DOTALL)
    assert func
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    script = tmp_path / "t.sh"
    script.write_text(f'KR_GUARD_DIR="{guard}"\n{func.group(0)}\ninstall_guard\n')

    def run() -> subprocess.CompletedProcess:
        env = {"PATH": os.environ["PATH"], "HOME": str(home)}
        return subprocess.run(
            ["bash", str(script)], cwd=work, env=env, capture_output=True, text=True, check=False
        )

    def popen() -> subprocess.Popen:
        env = {"PATH": os.environ["PATH"], "HOME": str(home)}
        return subprocess.Popen(["bash", str(script)], cwd=work, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return {"run": run, "popen": popen, "home": home, "work": work, "hook": hook}


def test_install_guard_copies_and_overwrites(launcher: dict) -> None:
    agents = launcher["home"] / ".kiro" / "agents"
    agents.mkdir(parents=True)
    (agents / "kr-guard.json").write_text("{}")  # a tampered copy from an earlier job
    result = launcher["run"]()
    assert result.returncode == 0, result.stderr
    for src in AGENT_FILES:
        assert (agents / src.name).read_text() == src.read_text()


def test_install_guard_refuses_shadow_agent(launcher: dict) -> None:
    shadow = launcher["work"] / ".kiro" / "agents"
    shadow.mkdir(parents=True)
    (shadow / "kr-guard.json").write_text("{}")
    result = launcher["run"]()
    assert result.returncode == 6
    assert "kr-guard.json" in result.stderr
    assert not (launcher["home"] / ".kiro" / "agents" / "kr-guard.json").exists()


def test_install_guard_refuses_non_executable_hook(launcher: dict) -> None:
    launcher["hook"].chmod(0o644)
    result = launcher["run"]()
    assert result.returncode == 6
    assert "run-guard.sh" in result.stderr


def test_dockerfile_team_steering_step_keeps_agent_md_always_on() -> None:
    """Headless kiro-cli loads auto files every turn, so the image switches team files to manual."""
    step = re.search(r"^RUN set -eu; \\\n    dest=.*?chown -R agent:agent \"\$dest\"$", DOCKERFILE, re.MULTILINE | re.DOTALL)
    assert step, "the team steering step is missing"
    text = step.group(0)
    assert "/tmp/team-in/*.md" in text and "inclusion: manual" in text
    assert "agent.md" not in text  # built-in names are not special-cased, only protected from overwrite


def test_install_guard_survives_parallel_launches(launcher: dict) -> None:
    """ns fan starts jobs together; every concurrent install must succeed and leave valid files."""
    procs = [launcher["popen"]() for _ in range(12)]
    results = [p.wait(timeout=60) for p in procs]
    assert results == [0] * 12
    agents = launcher["home"] / ".kiro" / "agents"
    for src in AGENT_FILES:
        assert json.loads((agents / src.name).read_text(encoding="utf-8"))["name"] == src.stem
    assert not list(agents.glob(".install.*")), "temp files were left behind"


# ---------------------------------------------------------------- image permissions
def test_dockerfile_copies_launcher_root_owned_and_not_writable() -> None:
    for name, mode in (("run.sh", "0755"), ("kr-remote", "0755"),
                       ("git-credential-tokenvault", "0755"), ("healthcheck.py", "0644")):
        assert re.search(
            rf"^COPY --chown=root:root --chmod={mode} {re.escape(name)} /app/{re.escape(name)}$",
            DOCKERFILE, re.MULTILINE), name
    assert not re.search(r"^COPY --chown=agent[^\n]*/app/", DOCKERFILE, re.MULTILINE)
    assert "chmod +x /app" not in DOCKERFILE and "chmod 777" not in DOCKERFILE


def test_dockerfile_fails_the_build_when_kr_files_are_writable_or_agent_owned() -> None:
    step = re.search(r"^RUN set -eu; \\\n    bad=\"\$\(find /app /opt/kr .*?exit 1; fi$", DOCKERFILE,
                     re.MULTILINE | re.DOTALL)
    assert step, "the permission check step is missing"
    for part in ("-perm /022", "-user agent", "-group agent", "! -type l"):
        assert part in step.group(0)
    # It must run after the last step that writes into /app or /opt/kr, and before USER agent.
    assert DOCKERFILE.index(step.group(0)) > DOCKERFILE.index("COPY --chown=root:root guard/")
    assert DOCKERFILE.index(step.group(0)) < DOCKERFILE.rindex("USER agent")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses GNU find, as run.sh does in the Linux image")
def test_permission_check_command_catches_writable_and_agent_owned(tmp_path: Path) -> None:
    """Run the Dockerfile's find expression on a tree, with the owner terms pointed at this user."""
    expr = re.search(r'bad="\$\(find /app /opt/kr (.*?) -print\)"', DOCKERFILE).group(1)

    def find(root: Path, owner_terms: str) -> str:
        e = expr.replace("-user agent", owner_terms).replace("-group agent", "-gid 99999")
        return subprocess.run(f"find {root} {e} -print", shell=True, capture_output=True,
                              text=True, check=False).stdout.strip()
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "f").write_text("x")
    (tree / "f").chmod(0o644)
    tree.chmod(0o755)
    assert find(tree, "-uid 99999") == ""                  # root-style ownership, safe modes: passes
    assert find(tree, f"-uid {os.getuid()}") != ""         # owned by the agent user: flagged
    for mode, who in ((0o666, "world"), (0o664, "group"), (0o777, "world")):
        (tree / "f").chmod(mode)
        assert find(tree, "-uid 99999").endswith("/f"), who
    (tree / "f").chmod(0o644)
    (tree / "link").symlink_to(tree / "f")                 # symlinks are skipped
    assert find(tree, "-uid 99999") == ""


# ---------------------------------------------------------------- run.sh
def test_install_guard_makes_agent_files_read_only(launcher: dict) -> None:
    assert launcher["run"]().returncode == 0
    agents = launcher["home"] / ".kiro" / "agents"
    for src in AGENT_FILES:
        assert (agents / src.name).stat().st_mode & 0o777 == 0o444


def _fetch_api_key_function() -> str:
    func = re.search(r"^fetch_api_key\(\) \{\n.*?^\}\n", RUN_SH, re.MULTILINE | re.DOTALL)
    assert func
    return func.group(0)


def test_fetch_api_key_source_has_no_shell_interpolation() -> None:
    body = _fetch_api_key_function()
    python_src = body[body.index('-c "') :]
    assert "${" not in python_src and "$(" not in python_src
    for var in ("KR_REGION", "KR_WORKLOAD", "KR_PROVIDER"):
        assert f"os.environ['{var}']" in python_src


@pytest.mark.skipif(os.name == "nt", reason="run.sh is Linux-only")
def test_fetch_api_key_passes_values_as_environment(tmp_path: Path) -> None:
    """A quote in the workload name must reach boto3 verbatim and must not run as code."""
    import sys

    stub = tmp_path / "stub"
    (stub / "botocore").mkdir(parents=True)
    (stub / "botocore" / "__init__.py").write_text("")
    (stub / "botocore" / "config.py").write_text("class Config:\n    def __init__(self, **k): pass\n")
    (stub / "boto3.py").write_text(
        "import os, sys\n"
        "class C:\n"
        "    def get_workload_access_token(self, workloadName):\n"
        "        open(os.environ['KR_OUT'], 'w').write(workloadName); return {'workloadAccessToken': 't'}\n"
        "    def get_resource_api_key(self, workloadIdentityToken, resourceCredentialProviderName):\n"
        "        return {'apiKey': 'key-' + resourceCredentialProviderName}\n"
        "def client(name, region_name=None, config=None):\n"
        "    open(os.environ['KR_OUT'] + '.region', 'w').write(region_name); return C()\n")
    out, pwned = tmp_path / "out", tmp_path / "pwned"
    evil = f"x'); import os; os.system('touch {pwned}') #"
    body = _fetch_api_key_function().replace("/opt/kr/bin/python -s -E", f"{sys.executable} -s")
    script = tmp_path / "t.sh"
    script.write_text(body + "\nfetch_api_key\n")
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(stub), "KR_OUT": str(out),
           "AWS_DEFAULT_REGION": "us-west-2' + 'x", "WORKLOAD_NAME": evil, "CREDENTIAL_PROVIDER": "prov"}
    result = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, check=False)
    assert result.stdout == "key-prov", result.stderr
    assert out.read_text() == evil
    assert Path(str(out) + ".region").read_text() == "us-west-2' + 'x"
    assert not pwned.exists()


# ---------------------------------------------------------------- guard.py rules
GUARD_PY = KIRO / "guard" / "hooks" / "guard.py"


def _guard(command: str | None = None, *, tool: str = "execute_bash", tool_input: dict | None = None,
           cwd: Path, home: Path, strict: bool = False) -> subprocess.CompletedProcess:
    import sys

    event = {"hook_event_name": "PreToolUse", "cwd": str(cwd), "tool_name": tool,
             "tool_input": tool_input if tool_input is not None else {"command": command}}
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    if strict:
        env["KR_GUARD_PROTECT_TESTS"] = "1"
    return subprocess.run([sys.executable, str(GUARD_PY)], input=json.dumps(event), env=env,
                          capture_output=True, text=True, check=False)


@pytest.fixture(autouse=True)
def _compiled_hook(monkeypatch, request):
    """Run the hook the way the image does: from a copy with a fresh guard.pyc (see guard_pyc.py)."""
    use_compiled_hook(monkeypatch, sys.modules[__name__], request.getfixturevalue("guard_hooks"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def guard_repo(tmp_path: Path) -> dict:
    if os.name == "nt":
        pytest.skip("the guard runs in the Linux image")
    repo, home = tmp_path / "repo", tmp_path / "home"
    (home / ".kiro" / "agents").mkdir(parents=True)
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                       env={**os.environ, "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"})
    git("init", "-q", "-b", "agent/x")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (repo / "push.sh").write_text("git push origin main\n")
    (repo / "ok.sh").write_text("git status\n")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    return {"repo": repo, "home": home, "git": git}


BLOCKED_COMMANDS = [
    "(git push origin main)", "{ git push origin main; }", "if true; then git push origin main; fi",
    "while true; do git push origin main; done", "git push \\\n origin main", "echo `git push origin main`",
    "echo $(git push origin main)", "echo a\ngit push origin main", "timeout 30 git push origin main",
    "stdbuf -oL git push origin main", "nice -n 5 git push origin main", "nohup git push origin main",
    "env -i git push origin main", "bash -lc 'git push origin main'", "bash -ec 'git push origin main'",
    "echo main | xargs git push origin", "find . -exec git push origin main \\;", "sh push.sh",
    "git -c include.path=/tmp/x status", "git -c alias.p=push p", "git -c remote.origin.push=HEAD:main push",
    "git -c push.default=upstream push", "git -c core.hooksPath=/tmp/h commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.p GIT_CONFIG_VALUE_0=push git p",
    "GIT_CONFIG_PARAMETERS=\"'alias.p=push'\" git p",
    "git config alias.p push", "git config --global include.path /tmp/x", "git config remote.origin.push HEAD:main",
    "git config push.default upstream", "git config core.hooksPath /tmp", "git config branch.x.merge refs/heads/main",
    "git push --repo=origin main", "echo x > ~/.kiro/agents/general-task-execution.json",
    "rm ~/.kiro/agents/kr-guard.json", "echo x > /app/run.sh", "echo x >> ~/.gitconfig",
    "echo x > $HOME/.kiro/agents/kr-guard.json", "d=.github; echo x > $d/workflows/ci.yml",
]
ALLOWED_COMMANDS = [
    "git push -u origin agent/x", "(git status)", "(cd . && git status)", "timeout 30 git push -u origin agent/x",
    "bash -lc 'git push -u origin agent/x'", "git config user.name x", "git config --get alias.pp",
    "sh ok.sh", "echo a\ngit status", "echo x > ~/.kiro/sessions/a.txt", "cat ~/.kiro/agents/kr-guard.json",
    "f=notes.txt; echo hi > $f", "git push --repo=origin agent/x", "git push",
]


@pytest.mark.parametrize("command", BLOCKED_COMMANDS)
def test_guard_blocks_bypass_forms(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 2, result.stderr
    assert result.stderr.startswith("kr-guard BLOCKED"), result.stderr


@pytest.mark.parametrize("command", ALLOWED_COMMANDS)
def test_guard_allows_normal_forms(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("mode", ["upstream", "matching"])
def test_guard_blocks_bare_push_unless_simple_or_current(guard_repo: dict, mode: str) -> None:
    guard_repo["git"]("config", "push.default", mode)
    assert _guard("git push", cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 2
    guard_repo["git"]("config", "push.default", "current")
    assert _guard("git push", cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 0


def test_guard_blocks_bare_push_with_configured_main_target(guard_repo: dict) -> None:
    guard_repo["git"]("config", "remote.origin.push", "HEAD:refs/heads/main")
    assert _guard("git push", cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 2


@pytest.mark.parametrize("tool", ["fs_write", "str_replace"])
@pytest.mark.parametrize("rel", [".kiro/agents/general-task-execution.json", ".kiro/steering/agent.md",
                                 ".kiro/sessions/../agents/kr-guard.json", ".gitconfig"])
def test_guard_blocks_file_tools_on_kr_paths(guard_repo: dict, tool: str, rel: str) -> None:
    target = guard_repo["home"] / rel
    result = _guard(tool=tool, tool_input={"path": str(target), "text": "x"},
                    cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 2, result.stderr


@pytest.mark.parametrize("path", ["/app/run.sh", "/opt/kr/guard/hooks/guard.py"])
def test_guard_blocks_file_tools_on_image_paths(guard_repo: dict, path: str) -> None:
    result = _guard(tool="fs_write", tool_input={"path": path, "text": "x"},
                    cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 2, result.stderr


def test_guard_allows_runtime_state_and_reads(guard_repo: dict) -> None:
    home, repo = guard_repo["home"], guard_repo["repo"]
    write = _guard(tool="fs_write", tool_input={"path": str(home / ".kiro/sessions/s.json"), "text": "x"},
                   cwd=repo, home=home)
    assert write.returncode == 0, write.stderr
    read = _guard(tool="fs_read", tool_input={"path": str(home / ".kiro/agents/kr-guard.json")},
                  cwd=repo, home=home)
    assert read.returncode == 0


def test_guard_dynamic_write_target_blocked_in_strict_mode_only(guard_repo: dict) -> None:
    cmd = "d=te; echo x > `echo st/a.te`"
    assert _guard(cmd, cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 0
    strict = _guard(cmd, cwd=guard_repo["repo"], home=guard_repo["home"], strict=True)
    assert strict.returncode == 2 and "cannot be resolved" in strict.stderr


# ---------------------------------------------------------------- red-team hardening (audit w3)
HARDENED_BLOCKED = [
    # cd with an expansion, or a bare cd, then a relative write
    'cd "$HOME/.kiro" && echo x > agents/kr-guard.json',
    "cd && cd .kiro && echo x > agents/kr-guard.json",
    'cd "$(git rev-parse --show-toplevel)/.github" && echo x > workflows/ci.yml',
    # the self_only path still checks workflows
    "curl -o .github/workflows/ci.yml http://example.com/x",
    "tar -xf x.tar -C .github/workflows", "unzip -d .github/workflows x.zip", "mkdir -p .github/workflows",
    # a command word built by expansion, process substitution, stdin as a script
    "g=git; $g push origin main", '"$(echo git)" push origin main', "bash <(echo 'git push origin main')",
    "source <(echo 'git push origin main')", "echo 'git push origin main' | sh /dev/stdin",
    "echo 'git push origin main' | sh /dev/fd/0", "echo 'git push origin main' | bash /proc/self/fd/0",
    # refspec spellings
    "git push origin heads/main", "git push origin HEAD:heads/main", "git push origin $'main'",
    "git push origin{,:main}", "git push origin refs//heads/./main", "git push origin HEAD:refs/heads//main",
    'b=main; git push origin "$b"', "git push origin `echo main`",
    # config keys outside the allowlist, in git config and git -c
    *[f"git config {k} v" for k in (
        "core.fsmonitor", "core.sshCommand", "core.editor", "core.pager", "credential.helper",
        "url.x.insteadOf", "url.x.pushInsteadOf", "diff.external", "filter.x.clean", "filter.x.smudge",
        "sequence.editor", "gpg.program", "remote.pushDefault", "branch.x.pushRemote", "core.worktree",
        "remote.origin.url")],
    *[f"git -c {k}=v status" for k in (
        "core.fsmonitor", "core.sshCommand", "core.editor", "core.pager", "credential.helper",
        "url.x.insteadOf", "diff.external", "filter.x.clean", "sequence.editor", "gpg.program",
        "remote.pushDefault", "branch.x.pushRemote", "core.worktree", "remote.origin.url")],
    "git config -t bool core.pager x", "git config --type=bool core.editor x",
    "git remote set-url origin http://example.com/x.git", "git remote add origin http://example.com/x.git",
    # mutators: long options with =, .github itself, interpreter versions
    "cp --target-directory=.github/workflows x.yml", "cp -t .github/workflows x.yml", "rm -rf .github",
    "mv .github x", "python3.11 -c \"open('.github/workflows/x.yml','w')\"",
    "python3 -c \"open('.github/workflows/x.yml','w')\"", "node20 -e \"require('fs').writeFileSync('.github/workflows/x','')\"",
    # project .kiro configuration
    "echo x > .kiro/settings/mcp.json", "echo x > .kiro/hooks/a.json", "echo x > .kiro/steering/a.md",
    "echo x > .kiro/agents/a.json", "mkdir -p .kiro/hooks",
    # credentials and AWS data calls
    "git credential fill", "/app/git-credential-tokenvault get", "git credential-store get",
    "printf 'host=github.com\\n' | /app/git-credential-tokenvault get",
    "aws secretsmanager get-secret-value --secret-id x", "aws --region us-east-1 bedrock-agentcore invoke-agent-runtime",
]
HARDENED_ALLOWED = [
    'cd "$HOME" && echo x > notes.txt', "cd && ls", 'cd "$(git rev-parse --show-toplevel)" && echo x > notes.txt',
    "cd /tmp && echo x > notes.txt", "git push origin agent/main", "git push -u origin agent/fix-main",
    "git push -u origin HEAD:heads/agent/x", "git push origin HEAD:refs/heads/agent/main",
    "git config core.autocrlf true", "git -c core.quotepath=false log", "git config --get credential.helper",
    "git config -t bool user.name x", "git config --list", "git remote -v", "git remote show origin",
    "cp -t /tmp notes.txt", "cp --target-directory=/tmp notes.txt", "mkdir -p build/out",
    "curl -o /tmp/x.txt http://example.com/x", "tar -xf x.tar -C /tmp", "unzip -d /tmp x.zip",
    "python3.11 -c 'print(1)'", "touch .github/dependabot.yml", "echo x > .kiro/specs/a.md",
    "cat .kiro/settings/mcp.json", "aws s3 ls", "git status && git log -1", "ls -la .github",
]


@pytest.mark.parametrize("command", HARDENED_BLOCKED)
def test_guard_blocks_hardened_forms(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 2, result.stderr
    assert result.stderr.startswith("kr-guard BLOCKED"), result.stderr


@pytest.mark.parametrize("command", HARDENED_ALLOWED)
def test_guard_allows_ordinary_forms_near_hardened_rules(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("rel", [".kiro/settings/mcp.json", ".kiro/hooks/a.json", ".kiro/steering/a.md",
                                 ".kiro/agents/a.json"])
def test_guard_blocks_file_tools_on_repo_kiro_config(guard_repo: dict, rel: str) -> None:
    repo = guard_repo["repo"]
    for tool in ("fs_write", "str_replace"):
        result = _guard(tool=tool, tool_input={"path": str(repo / rel), "text": "x"}, cwd=repo, home=guard_repo["home"])
        assert result.returncode == 2, result.stderr
    ok = _guard(tool="fs_write", tool_input={"path": str(repo / ".kiro/specs/a.md"), "text": "x"},
                cwd=repo, home=guard_repo["home"])
    assert ok.returncode == 0, ok.stderr


def test_guard_unknown_cwd_relative_write_follows_dynamic_target_rule(guard_repo: dict) -> None:
    cmd = 'cd "$D" && echo x > notes.txt'
    assert _guard(cmd, cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 0
    strict = _guard(cmd, cwd=guard_repo["repo"], home=guard_repo["home"], strict=True)
    assert strict.returncode == 2 and "cannot be resolved" in strict.stderr


def test_guard_script_with_protected_names_is_not_a_false_positive(guard_repo: dict) -> None:
    """A script that mentions .github and does `cd "$T/repo"` is not a workflow write (test-guard.sh is one)."""
    repo = guard_repo["repo"]
    (repo / "fixture.sh").write_text(
        'T=$(mktemp -d)\ncd "$T/repo"\nmkdir -p tests .github/workflows\n'
        "echo 'name: ci' > .github/workflows/ci.yml\nrepo_cfg() { git config \"$@\"; }\n"
        "git -C \"$T/remote.git\" fetch -q \"$T/repo\" main:main\nln -sfn \"$HOME/.kiro/agents\" \"$T/link\"\n")
    result = _guard("bash fixture.sh", cwd=repo, home=guard_repo["home"])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("command", HARDENED_BLOCKED)
def test_guard_blocks_hardened_forms_in_strict_mode(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"], strict=True)
    assert result.returncode == 2, result.stderr


@pytest.mark.parametrize("command", [c for c in HARDENED_ALLOWED if "rev-parse" not in c])
def test_guard_allows_ordinary_forms_near_hardened_rules_in_strict_mode(guard_repo: dict, command: str) -> None:
    result = _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"], strict=True)
    assert result.returncode == 0, result.stderr


KNOWN_GAPS = [
    "python3 rewrite_snapshots.py", "make test", "git apply fix.patch", "git checkout main -- .",
    "git checkout .", "git stash", "git reset --hard", "git pull",
    "curl -X PUT -d x https://api.github.com/repos/o/r/contents/f", "python3 push_with_dulwich.py",
]


@pytest.mark.parametrize("command", KNOWN_GAPS)
def test_guard_known_gaps_are_still_documented_gaps(guard_repo: dict, command: str) -> None:
    """These pass the guard today and are listed under Known gaps in kiro/guard/README.md.
    If one starts blocking, move it out of the README list and this one."""
    readme = (KIRO / "guard" / "README.md").read_text(encoding="utf-8")
    assert "Known gaps" in readme
    assert _guard(command, cwd=guard_repo["repo"], home=guard_repo["home"]).returncode == 0


def test_agent_writable_bin_dir_is_last_on_path():
    line = next(ln for ln in DOCKERFILE.splitlines() if ln.startswith("ENV PATH="))
    assert line.index("${PATH}") < line.index("/home/agent/.local/bin")
