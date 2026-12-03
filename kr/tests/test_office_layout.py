"""Layout rules of the office page that a browser check found broken (labels of the lobby crowd overlapped)."""

from __future__ import annotations

import re
from importlib import resources

PAGE = resources.files("kiro_remote").joinpath("office_static", "index.html").read_text(encoding="utf-8")


def const(name: str) -> int:
    match = re.search(rf"\b{name} = (\d+)", PAGE)
    assert match, name
    return int(match.group(1))


def test_lobby_labels_are_stacked_in_one_column_without_overlap():
    # Lobby characters stand 14 px apart but a label is about 28 px wide and 8 px high; side by side the
    # labels covered each other ("7 00", "6 00"). They must share one x and be at least one label apart in y.
    assert "const lobby = !!(c.slot && c.slot.pool === 'lobby' && !c.walking);" in PAGE
    assert const("LOBBY_LABEL_PITCH") >= 8
    slots = int(re.search(r"for \(let i = 0; i < (\d+); i\+\+\) addSlot\('lobby'", PAGE).group(1))
    last = const("LOBBY_LABEL_TOP") + (slots - 1) * const("LOBBY_LABEL_PITCH") + 8
    assert last < 478  # the stack ends above the door
