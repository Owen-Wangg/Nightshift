"""No AWS account ids or ARNs with an account in published docs, diagrams and media."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ID = re.compile(r"(?<![\w.-])\d{12}(?![\w.-])")
ARN = re.compile(r"arn:aws[\w-]*:[\w-]+:[\w-]*:\d{12}:")


def _files():
    for pattern in ("docs/media/*", "docs/research/*"):
        yield from (p for p in sorted(ROOT.glob(pattern)) if p.is_file())


def test_no_account_ids_in_docs_media_and_research():
    bad = []
    for path in _files():
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif"}:
            data = path.read_bytes()
            text = "".join(chr(b) if 32 <= b < 127 else " " for b in data)  # metadata text chunks
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        if ID.search(text) or ARN.search(text):
            bad.append(str(path.relative_to(ROOT)))
    assert not bad, f"account id or ARN found in: {bad}"


def test_scan_patterns_work():
    assert ID.search("account 123456789012 here") and ARN.search("arn:aws:iam::123456789012:role/x")
    assert not ID.search("1234567890123") and not ARN.search("arn:aws:iam::aws:policy/x")
