"""The flags in the user guide's command table must be the flags argparse accepts."""

import re
from pathlib import Path

from test_docs import USER_GUIDE, _flags_by_command

GLOBAL_FLAGS = {"--help", "--version", "--profile", "--region"}
# Commands whose every flag the table is expected to mention (the rest are described in other guides).
FULLY_DOCUMENTED = ("status", "sessions", "stop", "fan", "flow", "office", "logs", "cancel", "attach")


def _table_rows(path: Path) -> list[tuple[str, str]]:
    """(first cell, rest of the row) of every table row whose first cell is a `kr ...` command."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not re.match(r"\| `(?:ns|night|kr) ", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split(" | ", 1)]
        if len(cells) == 2:
            rows.append((cells[0], cells[1]))
    return rows


def _command(span: str) -> str | None:
    m = re.match(r"(?:ns|night|kr) ((?:admin )?[a-z][a-z-]*)", span)
    return m.group(1) if m else None


def _spans(text: str) -> list[str]:
    return re.findall(r"`([^`\n]+)`", text)


def _flags_in(text: str) -> list[str]:
    return re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", text)


def test_table_has_rows() -> None:
    assert len(_table_rows(USER_GUIDE)) > 15


def test_command_cells_use_real_flags() -> None:
    flags = _flags_by_command()
    wrong = []
    for first, _ in _table_rows(USER_GUIDE):
        for span in _spans(first):
            cmd = _command(span)
            if cmd is None:
                continue
            if cmd not in flags:
                wrong.append(f"kr {cmd} is not a command")
                continue
            for flag in _flags_in(span):
                if flag not in flags[cmd] | GLOBAL_FLAGS:
                    wrong.append(f"kr {cmd} {flag}")
    assert not wrong, f"the command table names flags argparse does not have: {wrong}"


def test_description_flags_belong_to_the_commands_of_the_row() -> None:
    """A flag in a description is accepted by the row's own command, or by a `kr <command>` named in the row."""
    flags = _flags_by_command()
    wrong = []
    for first, rest in _table_rows(USER_GUIDE):
        row_cmds = {c for c in map(_command, _spans(first) + _spans(rest)) if c in flags}
        allowed = set(GLOBAL_FLAGS).union(*(flags[c] for c in row_cmds))
        for span in _spans(rest):
            for flag in _flags_in(span):
                if flag not in allowed:
                    wrong.append(f"{first}: {flag}")
    assert not wrong, f"the command table names flags that none of its commands has: {wrong}"


def test_main_commands_have_every_flag_in_the_guide() -> None:
    flags = _flags_by_command()
    text = USER_GUIDE.read_text(encoding="utf-8")
    missing = [f"kr {cmd} {flag}" for cmd in FULLY_DOCUMENTED for flag in sorted(flags[cmd])
               if flag != "--help" and flag not in text]
    assert not missing, f"flags missing from docs/user-guide.md: {missing}"


def test_json_flags_are_in_their_rows() -> None:
    flags = _flags_by_command()
    for cmd in ("status", "sessions"):
        assert "--json" in flags[cmd]
        row = next(rest for first, rest in _table_rows(USER_GUIDE) if any(f"`{p} {cmd}`" in first for p in ("ns", "night", "kr")))
        assert "--json" in row, f"the `kr {cmd}` row does not mention --json"
