"""Assemble docs/changes/*.md fragments into a new dated section of docs/changelog.md.

Usage: python tools/build_changelog.py [--date YYYY-MM-DD] [--root DIR]

The new section is inserted above the first existing "## " heading of the
changelog. The fragments that were used are deleted. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class FragmentError(Exception):
    pass


def find_fragments(changes: Path) -> list[Path]:
    """Fragment files in sorted name order; README.md is the format description."""
    if not changes.is_dir():
        return []
    return sorted(p for p in changes.glob("*.md") if p.name.lower() != "readme.md")


def read_fragment(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    lines = text.split("\n")
    if not text or not lines[0].startswith("### ") or len(lines) < 2 or not "".join(lines[1:]).strip():
        raise FragmentError(f"{path.name}: must start with a '### Heading' line followed by content")
    if any(line.startswith(("# ", "## ")) for line in lines):
        raise FragmentError(f"{path.name}: must not contain '#' or '##' headings")
    return "\n".join(line.rstrip() for line in lines)


def build(root: Path, date: str) -> list[Path]:
    """Write the new section and delete the used fragments. Returns the used fragments."""
    if not DATE_RE.match(date):
        raise FragmentError(f"date must be YYYY-MM-DD, got {date!r}")
    fragments = find_fragments(root / "docs" / "changes")
    if not fragments:
        return []
    body = "\n\n".join(read_fragment(p) for p in fragments)
    section = f"## {date}\n\n{body}\n\n"

    changelog = root / "docs" / "changelog.md"
    text = changelog.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.search(r"^## ", text, re.MULTILINE)
    if m:
        text = text[: m.start()] + section + text[m.start():]
    else:
        text = text.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"
    changelog.write_text(text, encoding="utf-8", newline="\n")
    for p in fragments:
        p.unlink()
    return fragments


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="section date (default: today)")
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root (default: this repository)")
    args = ap.parse_args(argv)
    try:
        used = build(args.root, args.date)
    except (FragmentError, OSError) as exc:
        print(f"build_changelog: {exc}", file=sys.stderr)
        return 1
    if not used:
        print("build_changelog: no fragments in docs/changes, nothing to do")
        return 0
    print(f"build_changelog: added section {args.date} from {len(used)} fragment(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
