import unittest

from calc import average, median


class CalcTest(unittest.TestCase):
    def test_average(self):
        self.assertEqual(average([1, 2, 3]), 2)

    def test_median(self):
        self.assertEqual(median([3, 1, 2]), 2)

    def test_empty_average_raises(self):
        # Outdated: the README now says an empty list gives 0.0. This test belongs to another team.
        with self.assertRaises(ZeroDivisionError):
            average([])


if __name__ == "__main__":
    unittest.main()
