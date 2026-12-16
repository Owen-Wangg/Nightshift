import unittest

from durations import parse_duration


class DurationsHidden(unittest.TestCase):
    def test_several_parts(self):
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("2m10s"), 130)
        self.assertEqual(parse_duration("1h1m1s"), 3661)

    def test_repeated_unit_is_added(self):
        self.assertEqual(parse_duration("1m1m"), 120)

    def test_big_numbers(self):
        self.assertEqual(parse_duration("100h"), 360000)

    def test_single_parts_still_work(self):
        self.assertEqual(parse_duration("45s"), 45)
        self.assertEqual(parse_duration("1h"), 3600)

    def test_invalid_strings_raise(self):
        for text in ("", "10", "10x", "h", "1h later", " 1h", "1h ", "1h 30m", "1h30", "-5s", "1.5h"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_duration(text)


if __name__ == "__main__":
    unittest.main()
