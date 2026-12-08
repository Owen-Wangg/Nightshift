"""kr office module "share": served and registered, and its pure parts run in Node (caption, season, GIF encoder)."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from office_mod_helper import STATIC, check_module_is_served_and_registers

SOURCE = STATIC.joinpath("m-share.js").read_text(encoding="utf-8")


def test_m_share_is_served_and_registers():
    check_module_is_served_and_registers("share")


def test_source_never_builds_html_or_reaches_the_network():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch(", "XMLHttpRequest", "WebSocket", "http://", "https://"):
        assert bad not in SOURCE


def node_run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = (
        "let def; global.krOffice = { register: m => { def = m; return true; } };"
        "eval(require('fs').readFileSync(0, 'utf8'));"
        f"const T = def.testing; console.log(JSON.stringify((() => {{ {body} }})()));"
    )
    done = subprocess.run([node, "-e", script], input=SOURCE, check=False, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_caption_has_the_time_and_the_counts_and_nothing_else():
    jobs = [
        {"state": "running", "activity": "tool", "id": "j1-secret", "summary": "token=abc https://x.example/?k=1"},
        {"state": "running", "activity": "blocked"},
        {"state": "stale"},
        {"state": "finished", "exit_code": 0},
        {"state": "finished", "exit_code": 1},
        {"state": "finished", "exit_code": 2},
    ]
    text = node_run(f"return T.captionText({json.dumps(jobs)}, new Date(2026, 11, 8, 2, 49, 5).getTime());")
    assert text == "kr office - 2026-12-08 02:49 - 1 running, 1 blocked, 1 stale, 1 done, 2 failed"
    assert node_run("return T.captionText([], new Date(2026, 0, 2, 3, 4).getTime());") == "kr office - 2026-01-02 03:04 - no jobs"


def test_december_lights_by_date():
    got = node_run(
        "const f = (y, m, d) => T.inSeason(new Date(y, m, d).getTime(), null);"
        "return [f(2026, 10, 30), f(2026, 11, 1), f(2026, 11, 31), f(2027, 0, 6), f(2027, 0, 7), f(2026, 5, 1),"
        " T.inSeason(new Date(2026, 5, 1).getTime(), 'december')];"
    )
    assert got == [False, True, True, True, False, False, True]


def lzw_decode(data: bytes, count: int) -> list[int]:
    """A small GIF LZW decoder (min code size 8), to check the encoder against an independent reader."""
    size, bits, cur, pos = 9, 0, 0, 0
    table: list[tuple[int, ...]] = []
    out: list[int] = []
    prev: tuple[int, ...] | None = None

    def reset():
        nonlocal table, size, prev
        table = [(i,) for i in range(256)] + [(), ()]
        size, prev = 9, None

    reset()
    while len(out) < count:
        while bits < size:
            cur |= data[pos] << bits
            pos += 1
            bits += 8
        code, cur, bits = cur & ((1 << size) - 1), cur >> size, bits - size
        if code == 256:
            reset()
            continue
        if code == 257:
            break
        entry = table[code] if code < len(table) else (prev + (prev[0],) if prev else ())
        out.extend(entry)
        if prev is not None:
            table.append(prev + (entry[0],))
        prev = entry
        if len(table) == (1 << size) and size < 12:
            size += 1
    return out


def read_gif(blob: bytes):
    """(width, height, frames of palette indexes) from a GIF written by m-share.js."""
    assert blob[:6] == b"GIF89a" and blob[-1] == 0x3B
    w, h = blob[6] | blob[7] << 8, blob[8] | blob[9] << 8
    assert blob[10] == 0xF7
    pos = 13 + 768
    frames = []
    while blob[pos] != 0x3B:
        if blob[pos] == 0x21:  # an extension: label, then sub-blocks
            pos += 2
            while blob[pos]:
                pos += blob[pos] + 1
            pos += 1
        else:
            assert blob[pos] == 0x2C and blob[pos + 9] == 0 and blob[pos + 10] == 8
            pos += 11
            data = bytearray()
            while blob[pos]:
                data += blob[pos + 1 : pos + 1 + blob[pos]]
                pos += blob[pos] + 1
            pos += 1
            frames.append(lzw_decode(bytes(data), w * h))
    return w, h, frames


def test_gif_encoder_round_trips_flat_noisy_and_long_frames():
    # a flat frame, a noisy frame (more than 4096 table entries: the table is reset) and a gradient
    body = (
        "const w = 120, h = 90, n = w * h; let s = 12345;"
        "const rnd = () => (s = (s * 1103515245 + 12345) & 0x7fffffff) >> 8;"
        "const flat = new Uint8Array(n).fill(7), noisy = new Uint8Array(n).map(() => rnd() % 216),"
        " grad = new Uint8Array(n).map((_, i) => (i * 3) % 216);"
        "const gif = T.encodeGif([flat, noisy, grad], w, h, 20);"
        "return { gif: Array.from(gif), frames: [Array.from(flat), Array.from(noisy), Array.from(grad)] };"
    )
    res = node_run(body)
    w, h, frames = read_gif(bytes(res["gif"]))
    assert (w, h) == (120, 90)
    assert frames == res["frames"]


def test_quantize_maps_rgba_to_the_216_colour_cube():
    got = node_run("return Array.from(T.quantize(new Uint8Array([0,0,0,255, 255,255,255,255, 255,0,0,255, 51,102,153,255]), 4));")
    assert got == [0, 215, 180, 1 * 36 + 2 * 6 + 3]


FAKE_PAGE = """
const handlers = {}, keys = [], calls = [], prefs = { };
const node = () => ({ appendChild() {}, addEventListener() {}, classList: { toggle() {} }, remove() {}, set textContent(v) { this._t = v; }, get textContent() { return this._t; } });
global.document = { body: node(), hidden: false, getElementById: () => null, addEventListener: (n, f) => { if (n === 'keydown') keys.push(f); }, createElement: node };
const th = { ink: 'ink', muted: 'muted', paper: 'paper', paperInk: 'pi', accent: 'ac', good: 'g', bad: 'b', warn: 'w', info: 'i', blocked: 'bl', stale: 's', panel: 'p',
  roles: { dev: 'dev', qa: 'qa' } };
let flag = null, nowMs = new Date(2026, 5, 10).getTime();
const ctx = { set globalAlpha(v) { calls.push('alpha' + v); }, set fillStyle(v) {}, beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, fill() { calls.push('poly'); } };
const api = { theme: th, css() {}, el: () => node(), on: (n, f) => { handlers[n] = f; }, flag: () => flag, now: () => nowMs, jobs: () => [], reduced: () => false,
  rect: (...a) => calls.push(a.join(',')), text() {}, panel: { open() {} },
  prefs: { get: (k, d) => (k in prefs ? prefs[k] : d), set: (k, v) => { prefs[k] = v; handlers.pref({ key: k, value: v }); } } };
def.init(api);
const press = k => keys.forEach(f => f({ key: k, target: { tagName: 'DIV' } }));
const konami = () => T.KONAMI.forEach(k => press(k));
const frame = t => { calls.length = 0; def.drawFront(ctx, t); return calls.slice(); };
"""


def test_party_lights_and_prefs_with_a_fake_page():
    body = FAKE_PAGE + """
    handlers.tick({ now: nowMs, jobs: [{ role: 'dev' }, { role: 'qa' }, { role: 'x' }] });
    const out = {};
    out.quiet = frame(1).length;                               // June, no party: nothing is drawn
    konami();
    out.party = frame(1).length;
    out.partyStill = JSON.stringify(frame(0)) === JSON.stringify(frame(0));   // reduced motion draws t = 0: the same picture
    out.partyMoves = JSON.stringify(frame(0)) !== JSON.stringify(frame(0.5));
    konami();
    out.stopped = frame(1).length;                             // the code again ends it
    prefs['share-eggs'] = false; handlers.pref({ key: 'share-eggs', value: false });
    konami();
    out.offParty = frame(1).length;                            // eggs off: the code does nothing
    prefs['share-eggs'] = true; handlers.pref({ key: 'share-eggs', value: true });
    flag = 'december'; handlers.tick({ now: nowMs, jobs: [] });
    out.lights = frame(0).length;
    out.lightsStill = JSON.stringify(frame(0)) === JSON.stringify(frame(0));
    api.prefs.set('share', false);
    out.masterOff = frame(0).length;                           // the module switched off: no lights
    document.hidden = true; api.prefs.set('share', true);
    out.hidden = frame(0).length;                              // hidden tab: nothing drawn
    return out;
    """
    got = node_run(body)
    assert got["quiet"] == 0 and got["party"] > 100 and got["stopped"] == 0 and got["offParty"] == 0
    assert got["partyStill"] is True and got["partyMoves"] is True
    assert got["lights"] > 100 and got["lightsStill"] is True and got["masterOff"] == 0 and got["hidden"] == 0


def test_the_konami_code_needs_the_exact_sequence_and_ignores_typing():
    body = FAKE_PAGE + """
    const out = {};
    ['arrowup', 'arrowup', 'arrowdown', 'b', 'a'].forEach(press);
    out.wrong = frame(1).length;
    keys.forEach(f => T.KONAMI.forEach(k => f({ key: k, target: { tagName: 'INPUT' } })));
    out.typing = frame(1).length;
    ['x', 'ArrowUp', 'ArrowUp', 'ArrowDown', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'ArrowLeft', 'ArrowRight', 'B', 'A'].forEach(press);
    out.right = frame(1).length > 100;                          // a stray key first, and capital letters, still work
    return out;
    """
    assert node_run(body) == {"wrong": 0, "typing": 0, "right": True}
