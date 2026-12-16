"""The demo assets: the SVG renderer, the no-AWS server script, and the docs that show the pictures."""

from __future__ import annotations

import importlib.util
import re
import threading
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MEDIA = REPO / "docs" / "media"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_term2svg_escapes_text_and_respects_reduced_motion():
    svg = _load("term2svg").render("usage: ns <command> & more\nsecond", title="ns --help")
    assert "&lt;command&gt; &amp; more" in svg
    assert "prefers-reduced-motion" in svg and svg.count('class="l"') == 2
    assert "<title" in svg  # a text alternative


def test_term2svg_limits_lines_and_columns():
    svg = _load("term2svg").render("a" * 300 + "\nb\nc", max_lines=2, max_cols=50)
    assert svg.count('class="l"') == 2 and "…" in svg


def test_committed_help_svg_matches_the_real_help_text():
    svg = (MEDIA / "ns-help.svg").read_text(encoding="utf-8")
    assert "Run AI agent tasks" in svg and "Open a local pixel-art office" in svg


def test_serve_script_serves_the_page_with_the_stub():
    mod = _load("serve_office_demo")
    from test_office import BUCKET, DEV, StubS3

    from nightshift import office

    srv = office.make_server(StubS3(), BUCKET, DEV, port=0, token=mod.TOKEN)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/?token={mod.TOKEN}&demo=1&n=3"
        with urllib.request.urlopen(url, timeout=10) as reply:
            assert reply.status == 200 and b"demo" in reply.read()
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def test_office_doc_images_exist_have_alt_text_and_say_demo():
    doc = (REPO / "docs" / "office.md").read_text(encoding="utf-8")
    images = re.findall(r"!\[([^\]]*)\]\((media/[^)]+)\)", doc)
    assert len(images) >= 6
    for alt, path in images:
        assert (REPO / "docs" / path).is_file(), path
        assert len(alt) > 15, f"alt text too short for {path}"
        if path.startswith("media/office-"):
            assert "demo" in alt.lower(), f"{path} is not labelled as demo data"
    assert "no AWS" in doc and "from a checkout" in doc.lower()


def test_png_assets_are_real_pngs():
    for name in ("office-n0", "office-n12", "office-n30", "office-health-aws", "office-health-session", "office-demo"):
        assert (MEDIA / f"{name}.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", name
