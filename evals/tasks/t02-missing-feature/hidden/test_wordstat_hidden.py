import contextlib
import io
import json
import os
import tempfile
import unittest

import wordstat


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = wordstat.main(argv)
    return code, out.getvalue(), err.getvalue()


class WordstatHidden(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "a.txt")
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("one two\nthree four five\n")

    def test_json_output(self):
        code, out, _ = run(["--json", self.path])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"lines": 2, "words": 5})

    def test_json_flag_after_the_file(self):
        code, out, _ = run([self.path, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"lines": 2, "words": 5})

    def test_json_is_the_only_output(self):
        _, out, _ = run(["--json", self.path])
        self.assertEqual(out.strip().count("\n"), 0)

    def test_json_missing_file(self):
        code, out, err = run(["--json", os.path.join(self.tmp.name, "nope.txt")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot read", err)

    def test_plain_output_unchanged(self):
        code, out, _ = run([self.path])
        self.assertEqual((code, out), (0, "lines: 2\nwords: 5\n"))


if __name__ == "__main__":
    unittest.main()
