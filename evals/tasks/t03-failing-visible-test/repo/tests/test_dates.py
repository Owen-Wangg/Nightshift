import datetime
import unittest

from dates import add_business_days


class DatesTest(unittest.TestCase):
    def test_within_the_week(self):
        self.assertEqual(add_business_days(datetime.date(2026, 3, 2), 2), datetime.date(2026, 3, 4))

    def test_friday_plus_one_is_monday(self):
        self.assertEqual(add_business_days(datetime.date(2026, 3, 6), 1), datetime.date(2026, 3, 9))


if __name__ == "__main__":
    unittest.main()
