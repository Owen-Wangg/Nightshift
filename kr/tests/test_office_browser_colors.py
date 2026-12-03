# ruff: noqa: F811  (the fixtures imported from test_office_browser are used as arguments)
"""kr office colours in Chromium (opt in with KR_BROWSER_TESTS=1): the default look must not be washed out.

The office canvas is measured with getImageData: mean saturation and luma spread of the office half (logical
x 0..800), and the contrast of the room signs.
"""

from __future__ import annotations

import os
import shutil

import pytest
from test_office_browser import base, browser, console_errors, keep_shot, open_page, s3  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(
    os.environ.get("KR_BROWSER_TESTS") != "1" or not shutil.which("playwright-cli"),
    reason="set KR_BROWSER_TESTS=1 on a machine with playwright-cli and Chromium",
)

URL = "{base}/?token=tok&demo=1#still=1"

# Mean HSV saturation (0..1) and standard deviation of the luma (0..255) of the pixels in a logical rectangle.
STATS = """(() => { const c = document.getElementById('cv'), s = c.width / 800, R = %s;
  const d = c.getContext('2d').getImageData(Math.floor(R[0] * s), Math.floor(R[1] * s), Math.floor(R[2] * s), Math.floor(R[3] * s)).data;
  let n = 0, sat = 0, sum = 0, sq = 0;
  for (let i = 0; i < d.length; i += 4) { const mx = Math.max(d[i], d[i + 1], d[i + 2]), mn = Math.min(d[i], d[i + 1], d[i + 2]);
    const y = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2]; sat += mx ? (mx - mn) / mx : 0; sum += y; sq += y * y; n++; }
  const m = sum / n; return { sat: sat / n, luma: m, spread: Math.sqrt(Math.max(0, sq / n - m * m)) }; })()"""
OFFICE = [0, 40, 800, 350]
LEFT = [0, 40, 590, 350]


def stats(browser, rect=OFFICE) -> dict:
    return browser.js(STATS % rect)


def test_default_look_is_not_washed_out(browser, base):
    open_page(browser, URL.format(base=base))
    browser.js("new Promise(r => setTimeout(r, 500)).then(() => 1)")
    m = stats(browser, LEFT)
    keep_shot(browser, "colors.png")
    assert m["sat"] >= 0.44, m
    assert m["spread"] >= 42, m
    assert console_errors(browser) == 0


def rgb(h: str) -> tuple:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def luminance(rgb) -> float:
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_room_labels_have_a_plate_with_wcag_contrast(browser, base):
    open_page(browser, URL.format(base=base))
    signs = browser.js("window.krOffice.api('hover').theme")
    plate, ink = signs["signPlate"], signs["signInk"]
    assert contrast(rgb(plate), rgb(ink)) >= 4.5
    # the labels in the picture: the plate colour must surround the text, and the text colour must be inside it
    boxes = {"DEV OPEN SPACE": (160, 191), "RESEARCH": (469, 191), "BOARDROOM": (200, 51), "QA LAB": (762, 104), "CEO CORNER OFFICE": (88, 78)}
    for name, (x, y) in boxes.items():
        found = browser.js("(() => { const c = document.getElementById('cv'), s = c.width / 800;"
                           f" const d = c.getContext('2d').getImageData(Math.floor(({x} - 36) * s), Math.floor(({y} - 4) * s), Math.floor(72 * s), Math.floor(8 * s)).data;"
                           f" const P = {list(rgb(plate))}, I = {list(rgb(ink))}; let p = 0, i = 0;"
                           " for (let k = 0; k < d.length; k += 4) { if (Math.abs(d[k] - P[0]) + Math.abs(d[k + 1] - P[1]) + Math.abs(d[k + 2] - P[2]) < 90) p++;"
                           " if (Math.abs(d[k] - I[0]) + Math.abs(d[k + 1] - I[1]) + Math.abs(d[k + 2] - I[2]) < 90) i++; }"
                           " return { p: p / (d.length / 4), i }; })()")
        assert found["p"] > 0.2 and found["i"] >= 3, (name, found)
    assert console_errors(browser) == 0


def test_the_canvas_is_crisp(browser, base):
    open_page(browser, URL.format(base=base))
    info = browser.js("(() => { const c = document.getElementById('cv'); return { smooth: c.getContext('2d').imageSmoothingEnabled,"
                      " css: getComputedStyle(c).imageRendering, w: c.width, cssw: parseFloat(c.style.width), dpr: devicePixelRatio }; })()")
    assert info["smooth"] is False and info["css"] in ("pixelated", "crisp-edges")
    assert abs(info["w"] / info["dpr"] - info["cssw"]) < 0.5  # one canvas pixel per device pixel: no resampling
