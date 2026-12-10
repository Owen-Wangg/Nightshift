"""The optional team steering bundle: build context, conversion in the Dockerfile, same split for both engines."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from kiro_remote import provisioning as p
from kiro_remote.config import KrError

KIRO = Path(__file__).resolve().parents[2] / "kiro"
DOCKERFILE = (KIRO / "Dockerfile").read_text(encoding="utf-8")

linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("bash") is None or shutil.which("awk") is None,
    reason="runs the Dockerfile's shell step and run.sh with bash and awk",
)


def _source(tmp_path: Path) -> Path:
    src = tmp_path / "kiro"
    (src / "steering").mkdir(parents=True)
    for name in ("Dockerfile", "run.sh"):
        (src / name).write_text("x")
    (src / "steering" / "agent.md").write_text("---\ninclusion: always\n---\nAGENT\n")
    return src


def _team(tmp_path: Path) -> Path:
    team = tmp_path / "team"
    team.mkdir()
    (team / "safety.md").write_text("---\ninclusion: always\n---\nSAFETY\n")
    (team / "docs.md").write_text("---\ninclusion: auto\n---\nDOCS\n")
    (team / "plain.md").write_text("# PLAIN\nno front matter\n")
    (team / "notes.txt").write_text("not markdown")
    return team


def test_no_team_files_without_the_option(tmp_path):
    src = _source(tmp_path)
    (src / "team-steering").mkdir()  # a leftover in the source tree is never packaged
    (src / "team-steering" / "old.md").write_text("old")
    names = [name for _, name in p._image_files(src)]
    assert not [n for n in names if n.startswith("team-steering/")]
    assert list(p.steering_hashes(src)) == ["agent.md"]


def test_team_files_go_in_as_team_steering_and_change_the_digest(tmp_path):
    src, team = _source(tmp_path), _team(tmp_path)
    names = [name for _, name in p._image_files(src, team)]
    assert [n for n in names if n.startswith("team-steering/")] == [
        "team-steering/docs.md", "team-steering/plain.md", "team-steering/safety.md"]
    plain, with_team = p.steering_hashes(src), p.steering_hashes(src, team)
    assert p.steering_digest(plain) != p.steering_digest(with_team)
    (team / "docs.md").write_text("changed")
    assert p.steering_digest(with_team) != p.steering_digest(p.steering_hashes(src, team))
    target = tmp_path / "out.zip"
    p._zip_image_source(src, target, team)
    assert "team-steering/safety.md" in zipfile.ZipFile(target).namelist()


def test_team_file_named_like_a_builtin_is_refused(tmp_path):
    src, team = _source(tmp_path), _team(tmp_path)
    (team / "agent.md").write_text("x")
    with pytest.raises(KrError, match="agent.md"):
        p._image_files(src, team)


def test_team_steering_folder_comes_from_option_env_or_saved_config(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("KR_CONFIG_DIR", str(cfg))
    monkeypatch.delenv("KR_TEAM_STEERING", raising=False)
    saved, from_env, from_flag = tmp_path / "saved", tmp_path / "env", tmp_path / "flag"
    for folder in (saved, from_env, from_flag):
        folder.mkdir()
    assert p.resolve_team_steering(None) is None
    (cfg / "config.json").write_text(json.dumps({"engine": "claude", "team_steering": str(saved)}))
    assert p.resolve_team_steering(None) == saved.resolve()
    monkeypatch.setenv("KR_TEAM_STEERING", str(from_env))
    assert p.resolve_team_steering(None) == from_env.resolve()
    assert p.resolve_team_steering(str(from_flag)) == from_flag.resolve()
    with pytest.raises(KrError, match="does not exist"):
        p.resolve_team_steering(str(tmp_path / "missing"))
    p._save_team_steering(from_flag.resolve())
    data = json.loads((cfg / "config.json").read_text())
    assert data == {"engine": "claude", "team_steering": str(from_flag.resolve())}


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_old_git_ignored_steering_files_are_not_picked_up(tmp_path):
    src = _source(tmp_path)
    (src / ".gitignore").write_text("steering/old-*.md\n")
    (src / "steering" / "old-standards.md").write_text("---\ninclusion: always\n---\nOLD\n")
    subprocess.run(["git", "init", "-q"], cwd=src, check=True)
    assert p.ignored_steering(src) == ["old-standards.md"]
    assert list(p.steering_hashes(src)) == ["agent.md"]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_team_file_may_share_the_name_of_an_old_git_ignored_copy(tmp_path):
    # Moving old git-ignored copies into a team folder must work while the copies still exist.
    src, team = _source(tmp_path), _team(tmp_path)
    (src / ".gitignore").write_text("steering/safety.md\n")
    (src / "steering" / "safety.md").write_text("OLD COPY\n")
    subprocess.run(["git", "init", "-q"], cwd=src, check=True)
    names = [name for _, name in p._image_files(src, team)]
    assert "team-steering/safety.md" in names
    assert "steering/safety.md" not in names


def _run_conversion(tmp_path: Path, team: Path | None, builtin: dict[str, str] | None = None) -> Path:
    """Run the Dockerfile's team steering step with its two folders pointed into tmp_path."""
    step = re.search(r"^RUN (set -eu; \\\n    dest=.*?chown -R agent:agent \"\$dest\")$", DOCKERFILE,
                     re.DOTALL | re.MULTILINE)
    assert step
    dest, inbox = tmp_path / "steering", tmp_path / "team-in"
    dest.mkdir()
    inbox.mkdir()
    for name, text in (builtin or {}).items():
        (dest / name).write_text(text)
    if team is not None:
        for path in team.iterdir():
            shutil.copy(path, inbox / path.name)
    script = (step.group(1).replace("/home/agent/.kiro/steering", str(dest)).replace("/tmp/team-in", str(inbox))
              .replace('chown -R agent:agent "$dest"', "true"))
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return dest


def _inclusion(path: Path) -> str:
    return re.search(r"^inclusion: (.*)$", path.read_text(), re.MULTILINE).group(1).strip()


@linux_only
def test_conversion_keeps_always_and_makes_everything_else_manual(tmp_path):
    dest = _run_conversion(tmp_path, _team(tmp_path))
    assert sorted(f.name for f in dest.iterdir()) == ["docs.md", "plain.md", "safety.md"]
    assert _inclusion(dest / "safety.md") == "always"
    assert _inclusion(dest / "docs.md") == "manual"
    assert _inclusion(dest / "plain.md") == "manual"
    assert (dest / "plain.md").read_text().startswith("---\ninclusion: manual\n---\n# PLAIN")
    assert "inclusion: auto" not in (dest / "docs.md").read_text() and "DOCS" in (dest / "docs.md").read_text()


@linux_only
def test_conversion_without_a_bundle_changes_nothing(tmp_path):
    own = {"agent.md": "---\ninclusion: always\n---\nAGENT\n"}
    dest = _run_conversion(tmp_path, None, own)
    assert [f.name for f in dest.iterdir()] == ["agent.md"]


@linux_only
def test_conversion_refuses_a_name_clash_with_a_builtin_file(tmp_path):
    team = tmp_path / "t"
    team.mkdir()
    (team / "agent.md").write_text("x")
    with pytest.raises(AssertionError, match="built-in steering file"):
        _run_conversion(tmp_path, team, {"agent.md": "---\ninclusion: always\n---\nAGENT\n"})


def _claude_steering(tmp_path: Path, steering: Path) -> str:
    out = tmp_path / "claude.txt"
    script = f'export HOME="{tmp_path}/home"; KR_RUN_SH_LIB=1; . "{KIRO / "run.sh"}"; KR_STEERING_DIR="{steering}"; claude_steering "{out}"'
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return out.read_text()


@linux_only
def test_claude_gets_the_same_steering_files_as_kiro(tmp_path):
    """The real built-in files plus a converted team bundle: always files are in the text, the others listed."""
    dest = _run_conversion(tmp_path, _team(tmp_path))
    for path in (KIRO / "steering").glob("*.md"):
        if path.name != "project.example.md":
            shutil.copy(path, dest / path.name)
    text = _claude_steering(tmp_path, dest)
    for path in sorted(dest.glob("*.md")):
        inclusion = _inclusion(path) if "inclusion:" in path.read_text() else "always"
        if inclusion == "always":  # what Kiro loads every turn
            assert path.read_text().split("---\n", 2)[-1].strip().splitlines()[0] in text, path.name
            assert f"- {path}\n" not in text
        else:  # what Kiro leaves to be read on demand: listed with its path
            assert f"- {path}\n" in text, path.name
    assert "SAFETY" in text and "DOCS" not in text and "AGENT" not in text.replace("Agent", "")
    assert "agent-tools.md" in text.split("read on demand", 1)[1]


def test_no_organization_name_is_left_in_the_image_sources():
    files = [path for path in KIRO.rglob("*") if path.is_file() and "kr-lock" not in path.parts and ".venv" not in path.parts]
    files.append(Path(p.__file__))
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        assert "ubc-cic-" not in text, path
        assert "UBC CIC" not in text and "UBC-CIC standards" not in text, path
