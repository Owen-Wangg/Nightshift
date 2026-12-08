"""kr office module "events": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

from office_mod_helper import STATIC, check_module_is_served_and_registers


def test_m_events_is_served_and_registers():
    check_module_is_served_and_registers("events")


SOURCE = STATIC.joinpath("m-events.js").read_text(encoding="utf-8")
OFFICE = STATIC.joinpath("office.js").read_text(encoding="utf-8")


def test_m_events_draws_with_text_only_and_adds_no_network_access():
    for banned in ("innerHTML", "fetch(", "XMLHttpRequest", "WebSocket", "eval(", "localStorage"):
        assert banned not in SOURCE
    assert "api.prefs.get(NAME, true)" in SOURCE  # a pref named after the module, on by default
    assert "api.reduced()" in SOURCE and "document.hidden" in SOURCE


def test_m_events_desk_table_matches_the_office_slots():
    # the module mirrors the desk assignment of office.js; this fails when one side changes alone
    for line in (
        "addSlot('ceo', 88, 118, 70);",
        "addSlot('board', 214 + i * 38, 106, 38);",
        "DESK_ROWS = [222, 267, 312, 357]",
        "[58, 160, 262, 364, 466].forEach(x => addSlot('dev', x, y, 40)));",
        "[546, 628, 710].forEach(x => addSlot('qa', x, 122, 54));",
        "addSlot('research', 650, 248, 46); addSlot('research', 744, 248, 46);",
        "addSlot('ops', 650, 362, 48); addSlot('ops', 744, 362, 48);",
    ):
        assert line in OFFICE, line
    assert "addSlot('ceo', 88, 118);" in SOURCE and "addSlot('board', 214 + i * 38, 106);" in SOURCE
    assert "[222, 267, 312].forEach(y => [58, 160, 262, 364, 466].forEach(x => addSlot('dev', x, y)));" in SOURCE
    assert "[58, 160, 262, 364, 466].forEach(x => addSlot('hot', x, 357));" in SOURCE
    assert "[546, 628, 710].forEach(x => addSlot('qa', x, 122));" in SOURCE
    assert "addSlot('research', 650, 248); addSlot('research', 744, 248);" in SOURCE
    assert "addSlot('ops', 650, 362); addSlot('ops', 744, 362);" in SOURCE
