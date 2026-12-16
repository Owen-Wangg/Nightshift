"""Count lines and words of a text file."""

import argparse
import sys


def count(path):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    return len(text.splitlines()), len(text.split())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wordstat")
    parser.add_argument("file")
    args = parser.parse_args(argv)
    try:
        lines, words = count(args.file)
    except OSError:
        print(f"wordstat: cannot read {args.file}", file=sys.stderr)
        return 2
    print(f"lines: {lines}")
    print(f"words: {words}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
