"""Launcher and image checks for the kr-guard layer (Dockerfile, run.sh, agent JSON)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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
    chat = re.search(r"^  chat\)\n(.*?)\n    ;;", RUN_SH, re.MULTILINE | re.DOTALL)
    resume = re.search(r"^  resume\)\n(.*?)\n    ;;", RUN_SH, re.MULTILINE | re.DOTALL)
    assert chat and resume
    for block in (chat.group(1), resume.group(1)):
        assert "install_guard" in block
        assert "--agent kr-guard" in block
    interactive = re.search(r"^  interactive\)\n(.*?)\n    ;;", RUN_SH, re.MULTILINE | re.DOTALL)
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


def test_dockerfile_makes_org_standards_manual_except_safety_and_security() -> None:
    """Headless kiro-cli loads auto files every turn, so the image switches them to manual."""
    step = re.search(r"^RUN find /home/agent/\.kiro/steering .*?\{\} \+$", DOCKERFILE, re.MULTILINE | re.DOTALL)
    assert step, "the steering rewrite step is missing"
    text = step.group(0)
    assert "-name 'ubc-cic-*.md'" in text and "inclusion: manual" in text
    assert "! -name 'ubc-cic-production-safety.md'" in text
    assert "! -name 'ubc-cic-security-best-practices.md'" in text
    assert "agent.md" not in text  # agent.md stays always-on


def test_install_guard_survives_parallel_launches(launcher: dict) -> None:
    """kr fan starts jobs together; every concurrent install must succeed and leave valid files."""
    procs = [launcher["popen"]() for _ in range(12)]
    results = [p.wait(timeout=60) for p in procs]
    assert results == [0] * 12
    agents = launcher["home"] / ".kiro" / "agents"
    for src in AGENT_FILES:
        assert json.loads((agents / src.name).read_text(encoding="utf-8"))["name"] == src.stem
    assert not list(agents.glob(".install.*")), "temp files were left behind"
