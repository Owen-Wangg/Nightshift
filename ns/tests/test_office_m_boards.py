"""ns office module "boards": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

from office_mod_helper import check_module_is_served_and_registers


def test_m_boards_is_served_and_registers():
    check_module_is_served_and_registers("boards")


def test_m_boards_uses_only_text_content_and_the_page_data():
    from office_mod_helper import STATIC

    text = STATIC.joinpath("m-boards.js").read_text(encoding="utf-8")
    assert "innerHTML" not in text and "outerHTML" not in text and "fetch(" not in text
    assert "api.boards" in text and "TASKS" not in text and "ns-boards-wall" not in text
    assert "merged" not in text.lower()
