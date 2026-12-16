import unittest

import shipping
from shipping import shipping_cost

# Expected values computed from the original implementation.
CASES = [
    ("CA", 0.5, False, 700), ("CA", 1, False, 700), ("CA", 3, False, 1200), ("CA", 5, False, 1200),
    ("CA", 7, False, 1500), ("CA", 7.5, False, 1575), ("CA", 1, True, 1050), ("CA", 10, True, 2925),
    ("US", 0.2, False, 900), ("US", 4, False, 1600), ("US", 6, False, 1820), ("US", 6, True, 3276),
    ("US", 1, True, 1620), ("US", 20, False, 4900),
    ("FR", 1, False, 2000), ("FR", 2, False, 3500), ("FR", 8, False, 4700), ("FR", 8, True, 11750),
    ("JP", 0.1, True, 5000), ("", 5, False, 3500),
]


class ShippingHidden(unittest.TestCase):
    def test_same_results_as_before(self):
        for country, weight, express, expected in CASES:
            with self.subTest(country=country, weight=weight, express=express):
                self.assertEqual(shipping_cost(country, weight, express), expected)

    def test_helpers_exist(self):
        self.assertTrue(callable(getattr(shipping, "base_rate", None)))
        self.assertTrue(callable(getattr(shipping, "apply_express", None)))

    def test_base_rate(self):
        self.assertEqual(shipping.base_rate("US", 6), 1820)
        self.assertEqual(shipping.base_rate("FR", 1), 2000)

    def test_apply_express(self):
        self.assertEqual(shipping.apply_express(1000, "CA"), 1500)
        self.assertEqual(shipping.apply_express(1000, "US"), 1800)
        self.assertEqual(shipping.apply_express(1001, "XX"), 2502)

    def test_bad_weight_still_raises(self):
        with self.assertRaises(ValueError):
            shipping_cost("CA", 0)
        with self.assertRaises(ValueError):
            shipping.base_rate("CA", -1)


if __name__ == "__main__":
    unittest.main()
