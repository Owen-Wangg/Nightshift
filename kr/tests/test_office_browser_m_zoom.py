# ruff: noqa: F811
"""Sharp zoom of kr office in Chromium: the zoomed view is redrawn at device resolution (opt in with KR_BROWSER_TESTS=1)."""

from __future__ import annotations

import time

from test_office_browser import (  # noqa: F401 - the fixtures are used by name
    base,
    browser,
    console_errors,
    keep_shot,
    open_demo,
    pytestmark,
    s3,
)

# Draw the bitmap of the canvas the way the browser shows it (image-rendering pixelated, scaled to `dev` device pixels per logical pixel),
# and measure the edge density (share of horizontal neighbours that differ) and the strongest edge of a logical rect.
MEASURE = """(rect, dev, snap) => {
  const cv = document.getElementById('cv'), k = cv.width / 800;
  const w = Math.round(rect.w * dev), h = Math.round(rect.h * dev), o = document.createElement('canvas');
  o.width = w; o.height = h;
  const g = o.getContext('2d', { willReadFrequently: true }); g.imageSmoothingEnabled = false;
  const src = snap || cv, sk = snap ? snap.width / 800 : k;
  g.drawImage(src, rect.x * sk, rect.y * sk, rect.w * sk, rect.h * sk, 0, 0, w, h);
  const d = g.getImageData(0, 0, w, h).data; let diff = 0, n = 0, best = 0;
  for (let y = 0; y < h; y++) for (let x = 1; x < w; x++) {
    const i = (y * w + x) * 4, j = i - 4;
    const a = 0.3 * d[i] + 0.59 * d[i + 1] + 0.11 * d[i + 2], b = 0.3 * d[j] + 0.59 * d[j + 1] + 0.11 * d[j + 2];
    n++; if (Math.abs(a - b) > 12) diff++; best = Math.max(best, Math.abs(a - b));
  }
  return { density: diff / n, edge: best, w, h };
}"""


def zoom_and_wait(browser, rect_js: str, ms: int = 0) -> None:
    browser.js(f"(() => {{ window.__done = null; window.__z.camera.zoomTo({rect_js}, {ms}).then(v => {{ window.__done = v; }}); return 1; }})()")
    browser.wait("window.__done === true")
    time.sleep(0.4)


def setup(browser, base):
    open_demo(browser, base, "#still=1")
    browser.wait("document.getElementById('cv').getBoundingClientRect().width > 0")   # under load the first layout can come late
    browser.js("(() => { window.__z = krOffice.api('hover'); return 1; })()")


def test_zoomed_bitmap_matches_the_screen_and_the_text_edges_are_sharper_than_a_stretched_bitmap(browser, base):
    setup(browser, base)
    sign = "{ x: 20, y: 62, w: 140, h: 36 }"   # around the CEO CORNER OFFICE sign (z stays under the bitmap caps)
    browser.js("(() => { const c = document.getElementById('cv'), s = document.createElement('canvas'); s.width = c.width; s.height = c.height;"
               " s.getContext('2d').drawImage(c, 0, 0); window.__flat = s; return 1; })()")
    zoom_and_wait(browser, sign)
    st = browser.js("window.__z.camera.state()")
    assert st["zoomed"] and st["z"] > 3, st
    info = browser.js("(() => { const c = document.getElementById('cv'), r = c.getBoundingClientRect();"
                      " return { w: c.width, cssw: parseFloat(c.style.width), shown: r.width, dpr: devicePixelRatio, flat: window.__flat.width }; })()")
    # the bitmap has about one pixel per device pixel on screen, while the stretched one has 1/z of that
    device_w = info["shown"] * info["dpr"]
    assert info["w"] >= 0.98 * min(device_w, 8192, (16e6 * 800 / 390) ** 0.5), info
    assert info["flat"] < info["w"] / 2, info
    keep_shot(browser, "zoom-sign.png")
    dev = info["w"] / 800
    sharp = browser.js(f"({MEASURE})({sign}, {dev})")
    stretched = browser.js(f"({MEASURE})({sign}, {dev}, window.__flat)")
    assert sharp["edge"] >= 100, sharp   # text on the dark plate: a strong edge
    assert sharp["density"] > 1.1 * stretched["density"], (sharp, stretched)  # was 1.2: the office now starts at a larger scale, so a stretched bitmap is less blurry
    assert console_errors(browser) == 0


def test_a_board_stays_sharp_in_a_corner_and_zoom_out_gives_the_memory_back(browser, base):
    setup(browser, base)
    base_w = browser.js("document.getElementById('cv').width")
    zoom_and_wait(browser, "{ x: 400, y: 0, w: 400, h: 200 }", 300)
    big = browser.js("document.getElementById('cv').width")
    assert big > base_w * 1.5
    keep_shot(browser, "zoom-corner.png")
    zoom_and_wait(browser, "{ x: 0, y: 0, w: 800, h: 390 }", 0)
    browser.js("(() => { window.__done = null; window.__z.camera.reset(200).then(v => { window.__done = v; }); return 1; })()")
    browser.wait("window.__done === true")
    time.sleep(0.4)
    assert browser.js("document.getElementById('cv').width") == base_w
    assert browser.js("document.getElementById('world').style.transform") == ""
    keep_shot(browser, "zoom-reset.png")


def test_hit_testing_and_the_animation_survive_the_redraw(browser, base):
    setup(browser, base)
    before = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    browser.js("(() => { window.__done = null; window.__z.camera.zoomTo({ x: 416, y: 8, w: 384, h: 92 }, 400).then(v => { window.__done = v; });"
               " window.__w = []; const f = () => { window.__w.push(document.getElementById('cv').width); if (window.__done === null) requestAnimationFrame(f); }; f(); return 1; })()")
    browser.wait("window.__done === true")
    widths = browser.js("window.__w")
    assert len(set(widths)) == 1, widths   # one redraw when the move starts, none while it runs
    after = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    assert after[0] > before[0] * 1.5
    browser.js("(() => { window.__done = null; window.__z.camera.reset(0).then(v => { window.__done = v; }); return 1; })()")
    browser.wait("window.__done === true")
    back = browser.js("(() => { const r = document.getElementById('cv').getBoundingClientRect(); return [r.width, r.height]; })()")
    assert abs(back[0] - before[0]) < 1 and abs(back[1] - before[1]) < 1
    assert console_errors(browser) == 0
