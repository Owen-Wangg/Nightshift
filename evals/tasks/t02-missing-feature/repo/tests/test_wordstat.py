import contextlib
import io
import os
import tempfile
import unittest

import wordstat


class WordstatTest(unittest.TestCase):
    def test_plain_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("one two\nthree\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(wordstat.main([path]), 0)
            self.assertEqual(out.getvalue(), "lines: 2\nwords: 3\n")


if __name__ == "__main__":
    unittest.main()
