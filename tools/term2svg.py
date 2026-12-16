#!/usr/bin/env python3
"""Turn plain terminal text into a small animated SVG (standard library only).

    ns --help | python3 tools/term2svg.py --title "ns --help" --max-lines 40 > docs/media/ns-help.svg

Each line fades in one after the other. The animation is a CSS rule that is switched off under
prefers-reduced-motion, so the picture is then static. The text is the input, escaped; nothing is invented.
"""

from __future__ import annotations

import argparse
import sys
from xml.sax.saxutils import escape

CHAR_W, LINE_H, PAD_X, PAD_TOP = 8.4, 18, 16, 44


def render(text: str, title: str = "", max_lines: int = 0, max_cols: int = 100, step: float = 0.06) -> str:
    lines = [ln.expandtabs(4).rstrip() for ln in text.splitlines()]
    if max_lines:
        lines = lines[:max_lines]
    lines = [ln if len(ln) <= max_cols else ln[: max_cols - 1] + "…" for ln in lines]
    width = int(PAD_X * 2 + CHAR_W * max([len(ln) for ln in lines] + [len(title) + 4, 20]))
    height = PAD_TOP + LINE_H * len(lines) + 16
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"'
        ' role="img" aria-labelledby="t">',
        f'<title id="t">{escape(title or "Terminal output")}</title>',
        "<style>text{font:14px ui-monospace,Menlo,Consolas,monospace;fill:#d4d4d4;white-space:pre}"
        ".l{opacity:0;animation:in .2s forwards}@keyframes in{to{opacity:1}}"
        "@media (prefers-reduced-motion:reduce){.l{animation:none;opacity:1}}</style>",
        f'<rect width="{width}" height="{height}" rx="8" fill="#1e1e1e"/>',
        '<circle cx="20" cy="20" r="6" fill="#ff5f56"/><circle cx="40" cy="20" r="6" fill="#ffbd2e"/>'
        '<circle cx="60" cy="20" r="6" fill="#27c93f"/>',
        f'<text x="{width // 2}" y="25" text-anchor="middle" style="fill:#8a8a8a">{escape(title)}</text>',
    ]
    for i, ln in enumerate(lines):
        y = PAD_TOP + LINE_H * (i + 1) - 4
        out.append(f'<text class="l" x="{PAD_X}" y="{y}" style="animation-delay:{i * step:.2f}s" '
                   f'xml:space="preserve">{escape(ln)}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--title", default="")
    ap.add_argument("--max-lines", type=int, default=0)
    ap.add_argument("--max-cols", type=int, default=100)
    args = ap.parse_args(argv)
    sys.stdout.write(render(sys.stdin.read(), args.title, args.max_lines, args.max_cols))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
