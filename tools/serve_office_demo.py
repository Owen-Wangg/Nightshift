#!/usr/bin/env python3
"""Serve the Nightshift office page with generated demo data, with no AWS account.

Run it from a checkout:  cd kr && uv run python ../tools/serve_office_demo.py [--port 8765]

It starts the real `ns office` server on 127.0.0.1 over an empty in-memory S3 stub (the one the
tests use, kr/tests/test_office.py). The page's own demo mode (`?demo=1&n=N`) then draws N generated
jobs in the browser. Everything you see is demo data, not a real job. It never reads AWS.
Stop it with Ctrl-C.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kr" / "tests"))  # the test stub; this tool is for a checkout, not an installed package

TOKEN = "demo"  # loopback only, no data behind it


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 (default 8765; 0 picks a free one)")
    args = ap.parse_args(argv)
    from test_office import BUCKET, DEV, StubS3

    from nightshift import office

    server = office.make_server(StubS3(), BUCKET, DEV, port=args.port, token=TOKEN)
    port = server.server_address[1]
    print(f"Demo office (generated demo data, no AWS): http://127.0.0.1:{port}/?token={TOKEN}&demo=1&n=12", flush=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
