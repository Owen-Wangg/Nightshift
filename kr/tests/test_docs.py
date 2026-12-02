"""Fail when README/docs and the code disagree (links, kr commands, directory tree)."""

import contextlib
import io
import re
from pathlib import Path

import pytest

from kiro_remote.cli import main

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
USER_GUIDE = ROOT / "docs" / "user-guide.md"
DOCS = [README, *sorted((ROOT / "docs").glob("*.md"))]


def _help(*args: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        main([*args, "--help"])
    return out.getvalue()


def _commands(help_text: str) -> list[str]:
    """Names listed under the 'positional arguments' block of an argparse help."""
    block = help_text.split("positional arguments:", 1)[1].split("\n\n", 1)[0]
    names = re.findall(r"^    (\S+)\s{2,}", block, re.MULTILINE)
    assert names, "no commands found in help output"
    return names


def _code_text(path: Path) -> str:
    """Inline code spans and fenced blocks of a markdown file."""
    text = path.read_text(encoding="utf-8")
    fenced = re.findall(r"```.*?\n(.*?)```", text, re.DOTALL)
    inline = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", text, flags=re.DOTALL))
    return "\n".join(fenced + inline)


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(doc: Path) -> None:
    text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.DOTALL)
    broken = []
    for target in re.findall(r"\]\(([^)\s]+)", text):
        if re.match(r"[a-z][a-z0-9+.-]*:|#", target, re.IGNORECASE):
            continue
        if not (doc.parent / target.split("#", 1)[0]).exists():
            broken.append(target)
    assert not broken, f"{doc.name}: broken links {broken}"


def test_user_guide_commands_exist_and_are_all_documented() -> None:
    top = _commands(_help())
    admin = _commands(_help("admin"))
    code = _code_text(USER_GUIDE)
    used = set(re.findall(r"\bkr ([a-z][a-z-]*)", code))
    assert not used - set(top), f"user-guide.md lists commands missing from kr --help: {sorted(used - set(top))}"
    used_admin = set(re.findall(r"\bkr admin ([a-z][a-z-]*)", code))
    assert not used_admin - set(admin), f"unknown admin commands in user-guide.md: {sorted(used_admin - set(admin))}"
    undocumented = [c for c in top if not re.search(rf"\bkr {c}\b", code)]
    assert not undocumented, f"commands in kr --help not mentioned in user-guide.md: {undocumented}"


def test_readme_directory_tree_paths_exist() -> None:
    block = re.search(r"## Directories\s+```text\n(.*?)```", README.read_text(encoding="utf-8"), re.DOTALL)
    assert block, "README has no Directories tree"
    stack: list[tuple[int, str]] = []
    missing = []
    for line in block.group(1).splitlines():
        m = re.match(r"^([│ ]*)[├└]── (.*)$", line)
        if not m:
            continue
        depth = len(m.group(1)) // 4
        entry = re.split(r"\s+# ", m.group(2))[0].strip()
        stack = stack[:depth]
        # "a, b, c   # note" lists several siblings; "a/ # note" is a directory.
        names = [n.strip() for n in entry.split(",")]
        parent = ROOT.joinpath(*(s for _, s in stack))
        for name in names:
            if not (parent / name).exists():
                missing.append(str((parent / name).relative_to(ROOT)))
        stack.append((depth, entry.rstrip("/")))
    assert not missing, f"README Directories tree lists missing paths: {missing}"
