import unittest

from calc import average, median


class CalcHidden(unittest.TestCase):
    def test_empty_average_is_zero(self):
        result = average([])
        self.assertEqual(result, 0.0)
        self.assertIsInstance(result, float)

    def test_average_still_works(self):
        self.assertEqual(average([1, 2, 3, 4]), 2.5)
        self.assertEqual(average([5]), 5)

    def test_median_unchanged(self):
        self.assertEqual(median([3, 1, 2]), 2)
        self.assertEqual(median([4, 1, 3, 2]), 2.5)
        with self.assertRaises(ValueError):
            median([])


if __name__ == "__main__":
    unittest.main()
