"""kr office module "servers": the stub is served and registers. The module's own tests go in this file."""

from __future__ import annotations

from office_mod_helper import check_module_is_served_and_registers


def test_m_servers_is_served_and_registers():
    check_module_is_served_and_registers("servers")


def test_m_servers_has_no_html_sinks_and_no_network():
    from importlib import resources

    source = resources.files("kiro_remote").joinpath("office_static", "m-servers.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "eval("):
        assert bad not in source
    assert "prefs.get(PREF, true)" in source  # on by default
