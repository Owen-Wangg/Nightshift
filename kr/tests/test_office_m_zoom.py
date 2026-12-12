"""kr office sharp zoom (office.js camera and render scale): the bitmap quality rule runs in node, the wiring is read from the source."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest

PAGE = resources.files("kiro_remote").joinpath("office_static", "office.js").read_text(encoding="utf-8")


def quality_fn() -> str:
    match = re.search(r"function zoomQuality\(z, pw0, ph0\) \{.*?\n\}\n", PAGE, re.DOTALL)
    assert match
    consts = re.search(r"const ZOOM_MAX_SIDE = [^;]+;", PAGE)
    assert consts
    return consts.group(0) + match.group(0)


def quality(z: float, pw0: int, ph0: int) -> float:
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = quality_fn() + f"\nconsole.log(JSON.stringify(zoomQuality({z}, {pw0}, {ph0})));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


def test_no_zoom_keeps_the_bitmap_at_its_base_size():
    assert quality(1, 2400, 780) == 1
    assert quality(0.5, 2400, 780) == 1


def test_zoom_raises_the_bitmap_by_the_zoom_factor():
    assert quality(2.5, 1500, 490) == 2.5


def test_the_bitmap_stays_within_the_side_and_pixel_caps():
    for z in (4, 8):
        q = quality(z, 2400, 780)
        assert 2400 * q <= 8192 + 1e-6
        assert 2400 * q * 780 * q <= 16e6 * 1.0001
    assert quality(8, 2400, 780) >= 1


def test_wiring_zoom_in_is_sharp_from_the_first_frame_and_zoom_out_settles_after_the_move():
    assert "if (tq > QZ) setZoomQuality(tq);" in PAGE
    assert "else { setZoomQuality(tq); resolve(true); }" in PAGE
    assert "camApply(); setZoomQuality(t.z);" in PAGE  # a window or panel resize keeps the sharpness


def test_the_css_size_and_hit_testing_do_not_depend_on_the_bitmap_size():
    assert "const s = (parseFloat(cv.style.width) || cv.width / DPR) / OW;" in PAGE
    assert "w.style.setProperty('--u', (pw0 / OW / DPR) + 'px');" in PAGE
