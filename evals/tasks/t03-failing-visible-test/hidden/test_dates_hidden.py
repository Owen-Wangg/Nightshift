import datetime
import unittest

from dates import add_business_days

D = datetime.date


class DatesHidden(unittest.TestCase):
    def test_friday_plus_one(self):
        self.assertEqual(add_business_days(D(2026, 3, 6), 1), D(2026, 3, 9))

    def test_saturday_plus_one(self):
        self.assertEqual(add_business_days(D(2026, 3, 7), 1), D(2026, 3, 9))

    def test_sunday_plus_one(self):
        self.assertEqual(add_business_days(D(2026, 3, 8), 1), D(2026, 3, 9))

    def test_five_days_is_one_week(self):
        self.assertEqual(add_business_days(D(2026, 3, 4), 5), D(2026, 3, 11))

    def test_ten_days_is_two_weeks(self):
        self.assertEqual(add_business_days(D(2026, 3, 2), 10), D(2026, 3, 16))

    def test_zero_returns_start_even_on_a_weekend(self):
        self.assertEqual(add_business_days(D(2026, 3, 7), 0), D(2026, 3, 7))

    def test_month_end(self):
        self.assertEqual(add_business_days(D(2026, 1, 30), 2), D(2026, 2, 3))

    def test_negative_raises(self):
        with self.assertRaises(ValueError):
            add_business_days(D(2026, 3, 4), -1)


if __name__ == "__main__":
    unittest.main()
